import json, os, uuid
from pathlib import Path
from urllib.parse import quote

import google.auth
from google.auth.transport.requests import AuthorizedSession
from google.cloud import storage
from fastapi import FastAPI, Form, HTTPException
from fastapi.responses import StreamingResponse
from fastapi.middleware.cors import CORSMiddleware

PROJECT_ID = os.environ["GCP_PROJECT_ID"]
REGION = os.getenv("GCP_REGION", "asia-southeast1")
JOB_NAME = os.getenv("TRACKNET_JOB_NAME", "badminton-tracknet-worker-v3")
BUCKET_NAME = os.environ["GCS_BUCKET"]
UPLOAD_LIMIT_MB = int(os.getenv("UPLOAD_LIMIT_MB", "500"))
API_VERSION = "3a-cloud-api"

app = FastAPI(title="Badminton AI Coach Cloud API", version=API_VERSION)
# GitHub Pages is the production frontend. Always allow its origin even when
# ALLOWED_ORIGINS is configured for another environment; keep wildcard mode
# when explicitly configured as "*".
configured_origins = [x.strip() for x in os.getenv("ALLOWED_ORIGINS", "*").split(",") if x.strip()]
production_origins = ["https://hanzdroit.github.io"]
allowed_origins = ["*"] if "*" in configured_origins else list(dict.fromkeys(configured_origins + production_origins))
app.add_middleware(CORSMiddleware, allow_origins=allowed_origins,
                   allow_credentials=False, allow_methods=["GET","POST","OPTIONS"],
                   allow_headers=["*"], expose_headers=["Location","Range","Content-Range"])

credentials, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
session = AuthorizedSession(credentials)
storage_client = storage.Client(project=PROJECT_ID)
bucket = storage_client.bucket(BUCKET_NAME)
RUN_URL = f"https://run.googleapis.com/v2/projects/{PROJECT_ID}/locations/{REGION}/jobs/{JOB_NAME}:run"
OPS_URL = f"https://run.googleapis.com/v2/projects/{PROJECT_ID}/locations/{REGION}/operations"

def job_doc_path(job_id): return f"jobs/{job_id}.json"
def session_doc_path(session_id): return f"sessions/{session_id}.json"
def read_session(session_id):
    blob = bucket.blob(session_doc_path(session_id))
    if not blob.exists(): raise HTTPException(status_code=404, detail="Session not found.")
    return json.loads(blob.download_as_text())
def write_session(data):
    bucket.blob(session_doc_path(data["session_id"])).upload_from_string(json.dumps(data), content_type="application/json")
def update_session_match(session_id, match):
    data = read_session(session_id)
    existing = next((m for m in data.get("matches", []) if m.get("job_id") == match.get("job_id")), {})
    merged = {**existing, **match}
    data["matches"] = [m for m in data.get("matches", []) if m.get("job_id") != match.get("job_id")] + [merged]
    from datetime import datetime, timezone
    data["updated_at"] = datetime.now(timezone.utc).isoformat()
    write_session(data)
def read_job(job_id):
    blob = bucket.blob(job_doc_path(job_id))
    if not blob.exists(): raise HTTPException(status_code=404, detail="Job not found.")
    return json.loads(blob.download_as_text())
def write_job(data):
    bucket.blob(job_doc_path(data["job_id"])).upload_from_string(json.dumps(data), content_type="application/json")

@app.get("/")
def root():
    return {"app":"Badminton AI Coach Cloud API","version":API_VERSION,"status":"online"}

@app.get("/health")
def health():
    return {"status":"ok","version":API_VERSION,"api_ready":True,"upload_ready":True,
            "tracknet_ready":True,"inpaintnet_ready":True,"upload_limit_mb":UPLOAD_LIMIT_MB,"upload_mode":"direct_gcs_resumable",
            "features":{"resumable_uploads":True,"tracknet_shuttle_tracking":True,"movement_pose_data":True,"court_calibration_metadata":True,"post_match_analytics_payload":True,"audio_passthrough":True},
            "message":"V3 development API. Cloud deployment remains disabled until code review and end-to-end testing."}

@app.post("/api/v1/test-uploads")
def create_test_upload(filename: str = Form("test-video.mp4"),
                       size_bytes: int = Form(...),
                       content_type: str = Form("application/octet-stream"),
                       origin: str = Form("")):
    """Create a temporary upload target for testing browser-to-Storage transfer only."""
    if size_bytes <= 0:
        raise HTTPException(400, "Selected video is empty.")
    max_bytes = UPLOAD_LIMIT_MB * 1024 * 1024
    if size_bytes > max_bytes:
        raise HTTPException(413, f"Test video exceeds the {UPLOAD_LIMIT_MB} MB upload limit.")
    safe_filename = Path(filename or "test-video.mp4").name
    suffix = Path(safe_filename).suffix.lower()
    if suffix not in (".webm", ".mp4", ".mov", ".m4v"):
        raise HTTPException(400, "Choose an MP4, WebM, MOV or M4V video.")
    test_id = str(uuid.uuid4())
    object_name = f"test-uploads/{test_id}/{safe_filename}"
    blob = bucket.blob(object_name)
    try:
        upload_url = blob.create_resumable_upload_session(
            content_type=content_type or "application/octet-stream",
            origin=origin or None
        )
    except Exception as exc:
        raise HTTPException(502, f"Could not create test upload URL: {exc}")
    return {
        "test_id": test_id,
        "upload_url": upload_url,
        "chunk_size_bytes": 8 * 1024 * 1024,
        "max_upload_mb": UPLOAD_LIMIT_MB
    }


@app.post("/api/v1/test-uploads/{test_id}/complete")
def complete_test_upload(test_id: str, filename: str = Form(...), size_bytes: int = Form(...)):
    """Verify the temporary object size, then delete it; never create an analysis job."""
    safe_filename = Path(filename or "test-video.mp4").name
    object_name = f"test-uploads/{test_id}/{safe_filename}"
    blob = bucket.blob(object_name)
    if not blob.exists():
        raise HTTPException(404, "Test video was not found in Cloud Storage.")
    blob.reload()
    actual_size = int(blob.size or 0)
    if actual_size != int(size_bytes):
        blob.delete()
        raise HTTPException(409, f"Size mismatch: expected {size_bytes} bytes, received {actual_size}. Test object was deleted.")
    blob.delete()
    return {
        "test_id": test_id,
        "upload_verified": True,
        "video_size_bytes": actual_size,
        "temporary_object_deleted": True,
        "analysis_started": False,
        "message": "Cloud Storage upload verified successfully. Temporary test video deleted; no match or AI job was created."
    }


@app.post("/api/v1/sessions")
def create_session():
    from datetime import datetime, timezone
    session_id = str(uuid.uuid4())
    now = datetime.now(timezone.utc).isoformat()
    data = {"session_id":session_id,"created_at":now,"updated_at":now,"status":"active","matches":[]}
    write_session(data)
    return data

@app.get("/api/v1/sessions")
def list_sessions():
    items = []
    for blob in bucket.list_blobs(prefix="sessions/"):
        if blob.name.endswith(".json"):
            try: items.append(json.loads(blob.download_as_text()))
            except Exception: continue
    items.sort(key=lambda x: x.get("updated_at",""), reverse=True)
    return {"sessions":items}

@app.get("/api/v1/sessions/{session_id}")
def get_session(session_id: str):
    return read_session(session_id)

# V3s maintenance endpoint: preserve the active session and skip in-flight analysis jobs.
@app.post("/api/v1/sessions/clear-old")
def clear_old_sessions(active_session_id: str = ""):
    """Delete old completed/failed cloud sessions, preserving the active browser session and any in-flight jobs."""
    active_statuses = {"uploading", "queued", "processing"}
    deleted_sessions = 0
    deleted_matches = 0
    skipped_sessions = 0
    deleted_job_ids = []
    for session_blob in list(bucket.list_blobs(prefix="sessions/")):
        if not session_blob.name.endswith(".json"):
            continue
        try:
            session_data = json.loads(session_blob.download_as_text())
        except Exception:
            continue
        session_id = str(session_data.get("session_id", ""))
        if not session_id or session_id == active_session_id:
            continue
        matches = session_data.get("matches", []) or []
        jobs = []
        session_has_active_job = False
        for match in matches:
            job_id = match.get("job_id")
            if not job_id:
                continue
            try:
                job = read_job(job_id)
            except HTTPException as exc:
                if exc.status_code == 404:
                    continue
                raise
            jobs.append(job)
            if job.get("status") in active_statuses:
                session_has_active_job = True
        if session_has_active_job:
            skipped_sessions += 1
            continue
        for job in jobs:
            job_id = job.get("job_id")
            if not job_id:
                continue
            input_uri = job.get("input_uri", "")
            prefix = f"gs://{BUCKET_NAME}/"
            if input_uri.startswith(prefix):
                bucket.blob(input_uri[len(prefix):]).delete()
            for object_name in (job.get("movement_path"), f"shares/{job_id}.mp4"):
                if object_name:
                    bucket.blob(object_name).delete()
            output_uri = job.get("output_uri", "")
            if output_uri.startswith(prefix):
                output_prefix = output_uri[len(prefix):].rstrip("/") + "/"
                for result_blob in list(bucket.list_blobs(prefix=output_prefix)):
                    result_blob.delete()
            bucket.blob(job_doc_path(job_id)).delete()
            deleted_job_ids.append(job_id)
            deleted_matches += 1
        session_blob.delete()
        deleted_sessions += 1
    return {"deleted_sessions": deleted_sessions, "deleted_matches": deleted_matches,
            "skipped_sessions": skipped_sessions, "deleted_job_ids": deleted_job_ids}

@app.post("/api/v1/uploads")
def create_upload(session_id: str = Form(...), filename: str = Form("match.webm"),
                  size_bytes: int = Form(...), content_type: str = Form("application/octet-stream"),
                  match_type: str = Form("doubles"), max_players: int = Form(4),
                  source: str = Form("camera"), origin: str = Form("")):
    if match_type not in ("singles","doubles"): raise HTTPException(400,"Invalid match_type.")
    if max_players not in (1,2,3,4): raise HTTPException(400,"max_players must be 1-4.")
    if source not in ("camera","upload"): raise HTTPException(400,"source must be camera or upload.")
    if size_bytes <= 0: raise HTTPException(400,"Uploaded video is empty.")
    max_bytes = UPLOAD_LIMIT_MB * 1024 * 1024
    if size_bytes > max_bytes: raise HTTPException(413,f"Recording exceeds {UPLOAD_LIMIT_MB} MB limit.")
    read_session(session_id)
    safe_filename = Path(filename or "match.webm").name
    suffix = Path(safe_filename).suffix.lower()
    if suffix not in (".webm",".mp4",".mov",".m4v"): suffix = ".webm"
    job_id = str(uuid.uuid4())
    object_name = f"input/{job_id}{suffix}"
    video_blob = bucket.blob(object_name)
    movement_name = f"jobs/{job_id}.movement.json"
    movement_blob = bucket.blob(movement_name)
    try:
        upload_url = video_blob.create_resumable_upload_session(
            content_type=content_type or "application/octet-stream",
            origin=origin or None
        )
        movement_upload_url = movement_blob.create_resumable_upload_session(
            content_type="application/json",
            origin=origin or None
        )
    except Exception as exc:
        raise HTTPException(502,f"Could not create resumable Storage upload: {exc}")
    from datetime import datetime, timezone
    job = {"job_id":job_id,"status":"uploading","progress":0,"input_uri":f"gs://{BUCKET_NAME}/{object_name}",
           "output_uri":f"gs://{BUCKET_NAME}/results/{job_id}","filename":safe_filename,
           "size_bytes":size_bytes,"match_type":match_type,"max_players":max_players,
           "session_id":session_id,"movement_path":movement_name,
           "result_verified":False,"source_deleted":False,
           "app_version":"pending",
           "movement_frame_count":0,
           "court_calibrated":False,
           "created_at":datetime.now(timezone.utc).isoformat()}
    write_job(job)
    update_session_match(session_id, {"job_id":job_id,"filename":safe_filename,"status":"uploading",
        "created_at":job["created_at"],"size_bytes":size_bytes,"match_type":match_type,
        "max_players":max_players,"result_verified":False})
    return {"job_id":job_id,"session_id":session_id,"status":"uploading","upload_url":upload_url,
            "movement_upload_url":movement_upload_url,
            "chunk_size_bytes":8*1024*1024,"max_upload_mb":UPLOAD_LIMIT_MB}

@app.post("/api/v1/uploads/{job_id}/complete")
def complete_upload(job_id: str):
    job = read_job(job_id)
    if job.get("status") != "uploading": raise HTTPException(409,"Upload is not awaiting completion.")
    movement_blob = bucket.blob(job["movement_path"])
    if not movement_blob.exists():
        raise HTTPException(409,"Movement data upload is not present in Cloud Storage yet.")
    try:
        movement = json.loads(movement_blob.download_as_text())
    except Exception as exc:
        raise HTTPException(400,f"Movement JSON upload is invalid: {exc}")
    if not isinstance(movement,dict) or not isinstance(movement.get("frames"),list):
        raise HTTPException(400,"Movement JSON must contain a frames array.")
    if len(movement.get("frames",[])) > 1000000:
        raise HTTPException(413,"Movement JSON contains too many frames.")
    if movement.get("version") not in (None,"3a","3b","3c","3d","3e","3f","3g","3h","3i","3j","3k","3l","3m","3n","3s","3t","3u","3v","3w","3.0-dev","2.9b"):
        raise HTTPException(400,"Unsupported movement data version.")
    job["app_version"] = movement.get("version","unknown")
    job["movement_frame_count"] = int(movement.get("frameCount",len(movement["frames"])) or 0)
    job["court_calibrated"] = bool((movement.get("courtCalibration") or {}).get("calibrated"))
    input_uri = job.get("input_uri","")
    if not input_uri.startswith(f"gs://{BUCKET_NAME}/"):
        raise HTTPException(500,"Invalid upload destination.")
    object_name = input_uri.split(f"gs://{BUCKET_NAME}/",1)[1]
    video_blob = bucket.blob(object_name)
    if not video_blob.exists():
        raise HTTPException(409,"Video upload is not present in Cloud Storage yet.")
    video_blob.reload()
    actual_size = int(video_blob.size or 0)
    if actual_size != int(job.get("size_bytes",0)):
        raise HTTPException(409,f"Uploaded video size mismatch: expected {job.get('size_bytes')} bytes, received {actual_size}.")
    overrides = {"overrides":{"containerOverrides":[{"env":[
        {"name":"INPUT_URI","value":input_uri},
        {"name":"OUTPUT_URI","value":job["output_uri"]},
        {"name":"DELETE_SOURCE_AFTER_SUCCESS","value":"false"}
    ]}]}}
    response = session.post(RUN_URL,json=overrides,timeout=60)
    if not response.ok:
        bucket.blob(job["movement_path"]).delete()
        raise HTTPException(502,f"Could not start TrackNet job: {response.text[:1200]}")
    operation = response.json()
    job.update({"status":"queued","progress":0,"operation_name":operation.get("name"),
                "movement_frame_count":movement.get("frameCount",0)})
    write_job(job)
    update_session_match(job["session_id"], {"job_id":job_id,"filename":job.get("filename"),
        "status":"queued","created_at":job.get("created_at"),"size_bytes":actual_size,
        "match_type":job.get("match_type"),"max_players":job.get("max_players"),
        "result_verified":False})
    return {"job_id":job_id,"session_id":job["session_id"],"status":"queued",
            "upload_received":True,"video_size_bytes":actual_size,
            "movement_frame_count":movement.get("frameCount",0),
            "message":"Resumable video upload verified in Storage and TrackNet job queued."}

@app.get("/api/v1/jobs/{job_id}")
def job_status(job_id: str):
    job = read_job(job_id)
    share_blob = bucket.blob(f"shares/{job_id}.mp4")
    share_available = share_blob.exists()
    operation_name = job.get("operation_name")
    if not operation_name:
        return {"job_id":job_id,"status":job["status"],"progress":job["progress"],
                "share_video_available":share_available,
                "share_video_url":f"/api/v1/jobs/{job_id}/share" if share_available else None}
    op_response = session.get(f"https://run.googleapis.com/v2/{operation_name}", timeout=30)
    if not op_response.ok: raise HTTPException(502, f"Could not read Cloud Run operation: {op_response.text[:800]}")
    op = op_response.json()
    if not op.get("done"):
        job["status"]="processing"; write_job(job)
        return {"job_id":job_id,"status":"processing"}
    if op.get("error"):
        job["status"]="failed"; job["error"]=op["error"].get("message","Cloud Run execution failed.")
        write_job(job)
        return {"job_id":job_id,"status":"failed","progress":100,"error":job["error"]}
    execution = op.get("response",{})
    execution_name = execution.get("name") or (op.get("metadata") or {}).get("name")
    if not execution_name:
        job["status"]="failed"; job["error"]="Cloud Run operation completed without an execution name."
        write_job(job)
        return {"job_id":job_id,"status":"failed","progress":100,"error":job["error"]}
    exec_response = session.get(f"https://run.googleapis.com/v2/{execution_name}", timeout=30)
    if not exec_response.ok: raise HTTPException(502, f"Could not read execution: {exec_response.text[:800]}")
    execution_data = exec_response.json()
    conditions = execution_data.get("conditions",[])
    failed = any(c.get("type")=="Completed" and c.get("state")=="CONDITION_FAILED" for c in conditions)
    succeeded = any(c.get("type")=="Completed" and c.get("state")=="CONDITION_SUCCEEDED" for c in conditions)
    if failed:
        job["status"]="failed"; job["error"]="TrackNet Cloud Run execution failed. Check Cloud Run Job logs."
    elif succeeded:
        job["status"]="completed"; job["progress"]=100; job["execution_name"]=execution_name
    else:
        job["status"]="processing"
    write_job(job)
    if job.get("session_id"):
        update_session_match(job["session_id"], {"job_id":job_id,"filename":job.get("filename"),"status":job["status"],"size_bytes":job.get("size_bytes",0),"match_type":job.get("match_type"),"max_players":job.get("max_players"),"result_verified":job.get("result_verified",False),"error":job.get("error")})
    share_blob = bucket.blob(f"shares/{job_id}.mp4")
    share_available = share_blob.exists()
    return {"job_id":job_id,"session_id":job.get("session_id"),"status":job["status"],"progress":job["progress"],"error":job.get("error"),
            "share_video_available":share_available,
            "share_video_url":f"/api/v1/jobs/{job_id}/share" if share_available else None,
            "upload":{"received":True,"size_bytes":job["size_bytes"],"movement_frame_count":job.get("movement_frame_count",0)}}


@app.get("/api/v1/jobs/{job_id}/video")
def download_original_video(job_id: str):
    """Stream the retained original match video as a browser download."""
    job = read_job(job_id)
    input_uri = job.get("input_uri", "")
    prefix = f"gs://{BUCKET_NAME}/"
    if not input_uri.startswith(prefix):
        raise HTTPException(404, "Original video location is unavailable.")
    object_name = input_uri[len(prefix):]
    video_blob = bucket.blob(object_name)
    if not video_blob.exists():
        raise HTTPException(404, "Original video is no longer available in Cloud Storage.")
    video_blob.reload()
    filename = Path(job.get("filename") or Path(object_name).name).name
    content_type = video_blob.content_type or "application/octet-stream"

    def stream_video():
        with video_blob.open("rb") as source:
            while True:
                chunk = source.read(1024 * 1024)
                if not chunk:
                    break
                yield chunk

    return StreamingResponse(
        stream_video(),
        media_type=content_type,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Content-Length": str(video_blob.size or 0),
            "Cache-Control": "private, no-store"
        }
    )


@app.get("/api/v1/jobs/{job_id}/result")
def job_result(job_id: str):
    """Return verified TrackNet trajectory and recorded movement data for a completed match."""
    job = read_job(job_id)
    if job.get("status") != "completed":
        raise HTTPException(409, "Analysis is not completed yet.")

    output_uri = job.get("output_uri", "")
    if not output_uri.startswith(f"gs://{BUCKET_NAME}/"):
        raise HTTPException(500, "Job output location is invalid.")

    output_prefix = output_uri.split(f"gs://{BUCKET_NAME}/", 1)[1].rstrip("/")
    input_name = Path(job.get("input_uri", "").rsplit("/", 1)[-1]).stem
    if not output_prefix or not input_name:
        raise HTTPException(500, "Job input or output metadata is incomplete.")

    trajectory_blob = bucket.blob(f"{output_prefix}/{input_name}_trajectory.json")
    csv_blob = bucket.blob(f"{output_prefix}/{input_name}_ball.csv")
    if not trajectory_blob.exists() or not csv_blob.exists():
        raise HTTPException(404, "TrackNet result files are not available in Cloud Storage yet.")

    try:
        shuttle = json.loads(trajectory_blob.download_as_text())
    except Exception as exc:
        raise HTTPException(500, f"Could not read TrackNet trajectory JSON: {exc}")

    if not isinstance(shuttle, dict) or not isinstance(shuttle.get("points"), list):
        raise HTTPException(500, "TrackNet trajectory JSON has an invalid structure.")

    movement = {}
    movement_path = job.get("movement_path")
    if movement_path:
        movement_blob = bucket.blob(movement_path)
        if movement_blob.exists():
            try:
                movement = json.loads(movement_blob.download_as_text())
            except Exception:
                movement = {}

    job["result_verified"] = True
    job["result_point_count"] = len(shuttle["points"])
    job["result_uri"] = f"gs://{BUCKET_NAME}/{trajectory_blob.name}"
    write_job(job)

    return {
        "job_id": job_id,
        "video": {
            "frame_count": shuttle.get("frame_count", 0),
            "fps": shuttle.get("fps", 0),
            "width": shuttle.get("video_width", 0),
            "height": shuttle.get("video_height", 0)
        },
        "shuttle": shuttle,
        "movement": movement,
        "files": {
            "trajectory_json": f"gs://{BUCKET_NAME}/{trajectory_blob.name}",
            "ball_csv": f"gs://{BUCKET_NAME}/{csv_blob.name}"
        },
        "result_verified": True
    }



@app.post("/api/v1/ai-video-conversions")
def create_ai_video_conversion(filename: str = Form("ai-detection.webm"),
                               size_bytes: int = Form(...),
                               content_type: str = Form("video/webm"),
                               origin: str = Form("")):
    """Create a resumable upload for a locally rendered AI-overlay video."""
    if size_bytes <= 0:
        raise HTTPException(400, "AI Detection Video is empty.")
    if size_bytes > UPLOAD_LIMIT_MB * 1024 * 1024:
        raise HTTPException(413, f"AI Detection Video exceeds {UPLOAD_LIMIT_MB} MB.")
    safe_filename = Path(filename or "ai-detection.webm").name
    suffix = Path(safe_filename).suffix.lower()
    if suffix not in (".webm", ".mp4", ".mov", ".m4v"):
        suffix = ".webm"
    conversion_id = str(uuid.uuid4())
    object_name = f"ai-video-input/{conversion_id}{suffix}"
    blob = bucket.blob(object_name)
    try:
        upload_url = blob.create_resumable_upload_session(
            content_type=content_type or "application/octet-stream",
            origin=origin or None
        )
    except Exception as exc:
        raise HTTPException(502, f"Could not create AI video upload URL: {exc}")
    return {"conversion_id": conversion_id, "upload_url": upload_url,
            "chunk_size_bytes": 8 * 1024 * 1024, "max_upload_mb": UPLOAD_LIMIT_MB}


@app.post("/api/v1/ai-video-conversions/{conversion_id}/complete")
def complete_ai_video_conversion(conversion_id: str, filename: str = Form(...),
                                 size_bytes: int = Form(...)):
    safe_filename = Path(filename or "ai-detection.webm").name
    suffix = Path(safe_filename).suffix.lower()
    if suffix not in (".webm", ".mp4", ".mov", ".m4v"):
        suffix = ".webm"
    input_name = f"ai-video-input/{conversion_id}{suffix}"
    input_blob = bucket.blob(input_name)
    if not input_blob.exists():
        raise HTTPException(404, "Uploaded AI Detection Video was not found.")
    input_blob.reload()
    actual_size = int(input_blob.size or 0)
    if actual_size != int(size_bytes):
        raise HTTPException(409, f"AI video size mismatch: expected {size_bytes}, received {actual_size}.")
    share_uri = f"gs://{BUCKET_NAME}/ai-video-output/{conversion_id}.mp4"
    overrides = {"overrides":{"containerOverrides":[{"env":[
        {"name":"INPUT_URI","value":f"gs://{BUCKET_NAME}/{input_name}"},
        {"name":"OUTPUT_URI","value":f"gs://{BUCKET_NAME}/ai-video-output/{conversion_id}"},
        {"name":"SHARE_OUTPUT_URI","value":share_uri},
        {"name":"CONVERT_ONLY","value":"true"},
        {"name":"DELETE_SOURCE_AFTER_SUCCESS","value":"false"}
    ]}]}}
    response = session.post(RUN_URL, json=overrides, timeout=60)
    if not response.ok:
        raise HTTPException(502, f"Could not start AI video conversion: {response.text[:1000]}")
    operation_name = response.json().get("name")
    bucket.blob(f"ai-video-conversions/{conversion_id}.json").upload_from_string(
        json.dumps({"conversion_id":conversion_id,"status":"converting","operation_name":operation_name,
                    "input_uri":f"gs://{BUCKET_NAME}/{input_name}","output_uri":share_uri}),
        content_type="application/json")
    return {"conversion_id":conversion_id,"status":"converting",
            "operation_name":operation_name}


@app.get("/api/v1/ai-video-conversions/{conversion_id}")
def ai_video_conversion_status(conversion_id: str):
    blob = bucket.blob(f"ai-video-output/{conversion_id}.mp4")
    if blob.exists():
        blob.reload()
        return {"conversion_id":conversion_id,"status":"completed","size_bytes":int(blob.size or 0),
                "download_url":f"/api/v1/ai-video-conversions/{conversion_id}/download"}
    metadata_blob = bucket.blob(f"ai-video-conversions/{conversion_id}.json")
    if metadata_blob.exists():
        metadata = json.loads(metadata_blob.download_as_text())
        operation_name = metadata.get("operation_name")
        if operation_name:
            operation_response = session.get(f"https://run.googleapis.com/v2/{operation_name}", timeout=20)
            if operation_response.ok:
                operation = operation_response.json()
                if operation.get("done") and operation.get("error"):
                    return {"conversion_id":conversion_id,"status":"failed",
                            "error":operation["error"].get("message","Cloud conversion job failed.")}
    return {"conversion_id":conversion_id,"status":"converting"}


@app.get("/api/v1/ai-video-conversions/{conversion_id}/download")
def download_ai_video_conversion(conversion_id: str):
    blob = bucket.blob(f"ai-video-output/{conversion_id}.mp4")
    if not blob.exists():
        raise HTTPException(404, "Converted AI Detection MP4 is not ready yet.")
    blob.reload()
    def stream_video():
        with blob.open("rb") as source:
            while True:
                chunk = source.read(8 * 1024 * 1024)
                if not chunk:
                    break
                yield chunk
    headers = {"Content-Disposition":f'attachment; filename="badminton_ai_detection_{conversion_id}.mp4"',
               "Content-Length":str(blob.size or 0),"Cache-Control":"private, no-store"}
    return StreamingResponse(stream_video(), media_type="video/mp4", headers=headers)


@app.get("/api/v1/jobs/{job_id}/share")
def download_share_video(job_id: str):
    """Stream the normalized H.264/AAC MP4 copy for download and WhatsApp sharing."""
    blob = bucket.blob(f"shares/{job_id}.mp4")
    if not blob.exists():
        raise HTTPException(404, "WhatsApp-ready MP4 is not ready yet. The worker must finish video conversion first.")
    blob.reload()

    def stream_video():
        with blob.open("rb") as source:
            while True:
                chunk = source.read(8 * 1024 * 1024)
                if not chunk:
                    break
                yield chunk

    headers = {
        "Content-Disposition": f'attachment; filename="badminton_match_{job_id}.mp4"',
        "Content-Length": str(blob.size or 0),
        "Cache-Control": "private, no-store",
        "Accept-Ranges": "none",
    }
    return StreamingResponse(stream_video(), media_type="video/mp4", headers=headers)


@app.get("/api/v1/jobs/{job_id}/result")
def job_result(job_id: str):
    job = read_job(job_id)
    if job.get("status") != "completed": raise HTTPException(409,"Analysis is not complete.")
    result_blob = bucket.blob(f"results/{job_id}/{job_id}_trajectory.json")
    movement_blob = bucket.blob(job["movement_path"])
    if not result_blob.exists(): raise HTTPException(404,"Trajectory JSON not found in Storage.")
    if not movement_blob.exists(): raise HTTPException(404,"Movement JSON not found in Storage.")
    try:
        shuttle = json.loads(result_blob.download_as_text())
        movement = json.loads(movement_blob.download_as_text())
        if not isinstance(shuttle, dict) or not isinstance(shuttle.get("points"), list): raise ValueError("Trajectory points missing.")
        if not isinstance(movement, dict) or not isinstance(movement.get("frames"), list): raise ValueError("Movement frames missing.")
    except Exception as exc:
        job["result_verified"] = False
        job["verification_error"] = str(exc)
        write_job(job)
        raise HTTPException(422, f"Stored results failed verification: {exc}")
    # Persist successful result verification before attempting source deletion.
    job["result_verified"] = True
    write_job(job)
    input_uri = job.get("input_uri", "")
    if input_uri.startswith(f"gs://{BUCKET_NAME}/") and not job.get("source_deleted"):
        source_name = input_uri.split(f"gs://{BUCKET_NAME}/",1)[1]
        source_blob = bucket.blob(source_name)
        if source_blob.exists(): source_blob.delete()
        job["source_deleted"] = True
        write_job(job)
    if job.get("session_id"):
        update_session_match(job["session_id"], {"job_id":job_id,"filename":job.get("filename"),"status":"completed","size_bytes":job.get("size_bytes",0),"match_type":job.get("match_type"),"max_players":job.get("max_players"),"result_verified":True,"source_deleted":job.get("source_deleted",False)})
    return {"job_id":job_id,"session_id":job.get("session_id"),"status":"completed","result_verified":True,"source_deleted":job.get("source_deleted",False),"video":{"frame_count":shuttle.get("frame_count"),"fps":shuttle.get("fps")},"shuttle":shuttle,"movement":movement}
