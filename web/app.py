"""
ProphET Web Interface — FastAPI application.

Wraps the Perl ProphET_standalone.pl pipeline with an async HTTP API and
serves a simple HTML frontend.  Jobs are executed as background subprocesses;
inputs and outputs are stored on S3 (when S3_BUCKET is set) and/or on local
disk.

Environment variables
---------------------
S3_BUCKET    : S3 bucket name for inputs / outputs.  If unset, local disk only.
AWS_REGION   : AWS region (default: us-east-1).
PROPHET_DIR  : Root directory of the ProphET installation (default: /app).
WORK_DIR     : Scratch directory for job files (default: /tmp/prophet_jobs).
"""

import json
import logging
import os
import subprocess
import tempfile
import uuid
from datetime import datetime
from pathlib import Path
from typing import Optional

import boto3
import botocore
from fastapi import BackgroundTasks, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("prophet")

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
S3_BUCKET = os.environ.get("S3_BUCKET", "")
AWS_REGION = os.environ.get("AWS_REGION", "us-east-1")
PROPHET_DIR = Path(os.environ.get("PROPHET_DIR", "/app"))
WORK_DIR = Path(os.environ.get("WORK_DIR", "/tmp/prophet_jobs"))

WORK_DIR.mkdir(parents=True, exist_ok=True)

# S3 client — None when no bucket configured
_s3 = None
if S3_BUCKET:
    try:
        _s3 = boto3.client("s3", region_name=AWS_REGION)
    except Exception as exc:  # pragma: no cover
        log.warning("Could not initialise S3 client: %s", exc)

# In-memory job registry  {job_id: dict}
_jobs: dict = {}

# ---------------------------------------------------------------------------
# FastAPI app
# ---------------------------------------------------------------------------
app = FastAPI(title="ProphET Web Interface", version="1.0.0")


# ---------------------------------------------------------------------------
# S3 helpers
# ---------------------------------------------------------------------------

def _upload(local: str, key: str) -> None:
    if _s3 and S3_BUCKET:
        _s3.upload_file(local, S3_BUCKET, key)


def _download(key: str, local: str) -> None:
    if _s3 and S3_BUCKET:
        _s3.download_file(S3_BUCKET, key, local)


def _presigned(key: str) -> Optional[str]:
    if _s3 and S3_BUCKET:
        return _s3.generate_presigned_url(
            "get_object",
            Params={"Bucket": S3_BUCKET, "Key": key},
            ExpiresIn=3600,
        )
    return None


def _persist_status(job_id: str) -> None:
    """Write job status JSON to S3 (best-effort)."""
    if _s3 and S3_BUCKET:
        try:
            _s3.put_object(
                Bucket=S3_BUCKET,
                Key=f"jobs/{job_id}/status.json",
                Body=json.dumps(_jobs[job_id]),
            )
        except Exception as exc:
            log.warning("Could not persist status for %s: %s", job_id, exc)


# ---------------------------------------------------------------------------
# Background job runner
# ---------------------------------------------------------------------------

def _run_job(
    job_id: str,
    fasta_path: str,
    gff_path: str,
    outdir: str,
    gff_trna_path: Optional[str],
    evalue_cutoff: str,
    window_size: str,
) -> None:
    _jobs[job_id]["status"] = "running"
    _jobs[job_id]["updated_at"] = datetime.utcnow().isoformat()
    _persist_status(job_id)

    try:
        cmd = [
            "perl",
            str(PROPHET_DIR / "ProphET_standalone.pl"),
            "--fasta_in", fasta_path,
            "--gff_in", gff_path,
            "--outdir", outdir,
            "--evalue_cutoff", evalue_cutoff,
            "--window_size", window_size,
        ]
        if gff_trna_path:
            cmd += ["--gff_trna", gff_trna_path]

        log.info("Running job %s: %s", job_id, " ".join(cmd))

        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            cwd=str(PROPHET_DIR),
            timeout=3600,
        )

        if proc.returncode != 0:
            raise RuntimeError(f"ProphET exited {proc.returncode}:\n{proc.stderr[-4000:]}")

        # Collect output files and upload to S3
        result_files = []
        for f in sorted(Path(outdir).iterdir()):
            if not f.is_file():
                continue
            s3_key = f"jobs/{job_id}/output/{f.name}"
            _upload(str(f), s3_key)
            result_files.append({"name": f.name, "url": f"/api/jobs/{job_id}/results/{f.name}"})

        _jobs[job_id].update(
            status="completed",
            results=result_files,
            stdout=proc.stdout[-5000:],
        )
        log.info("Job %s completed with %d output files", job_id, len(result_files))

    except subprocess.TimeoutExpired:
        _jobs[job_id].update(status="failed", error="Job timed out after 1 hour.")
    except Exception as exc:
        _jobs[job_id].update(status="failed", error=str(exc))
        log.exception("Job %s failed", job_id)
    finally:
        _jobs[job_id]["updated_at"] = datetime.utcnow().isoformat()
        _persist_status(job_id)


# ---------------------------------------------------------------------------
# API endpoints
# ---------------------------------------------------------------------------

@app.post("/api/jobs", status_code=202)
async def submit_job(
    background_tasks: BackgroundTasks,
    fasta_file: UploadFile = File(..., description="Bacterial genome FASTA"),
    gff_file: UploadFile = File(..., description="Bacterial GFF3 annotation"),
    gff_trna_file: Optional[UploadFile] = File(None, description="tRNA GFF3 (optional)"),
    evalue_cutoff: str = Form("0.00001", description="BLAST e-value cutoff"),
    window_size: str = Form("10000", description="Sliding window size (bp, min 1000)"),
):
    """Submit a new ProphET job.  Returns immediately with a job_id."""
    job_id = str(uuid.uuid4())
    job_dir = WORK_DIR / job_id
    input_dir = job_dir / "input"
    output_dir = job_dir / "output"
    input_dir.mkdir(parents=True)
    output_dir.mkdir(parents=True)

    # Persist uploaded files locally
    fasta_path = str(input_dir / "genome.fasta")
    gff_path = str(input_dir / "genome.gff")
    gff_trna_path: Optional[str] = None

    with open(fasta_path, "wb") as fh:
        fh.write(await fasta_file.read())
    with open(gff_path, "wb") as fh:
        fh.write(await gff_file.read())
    if gff_trna_file and gff_trna_file.filename:
        gff_trna_path = str(input_dir / "trna.gff")
        with open(gff_trna_path, "wb") as fh:
            fh.write(await gff_trna_file.read())

    # Mirror inputs to S3
    _upload(fasta_path, f"jobs/{job_id}/input/genome.fasta")
    _upload(gff_path, f"jobs/{job_id}/input/genome.gff")
    if gff_trna_path:
        _upload(gff_trna_path, f"jobs/{job_id}/input/trna.gff")

    now = datetime.utcnow().isoformat()
    _jobs[job_id] = {
        "job_id": job_id,
        "status": "queued",
        "created_at": now,
        "updated_at": now,
        "results": None,
        "error": None,
    }
    _persist_status(job_id)

    background_tasks.add_task(
        _run_job,
        job_id=job_id,
        fasta_path=fasta_path,
        gff_path=gff_path,
        outdir=str(output_dir),
        gff_trna_path=gff_trna_path,
        evalue_cutoff=evalue_cutoff,
        window_size=window_size,
    )

    return {"job_id": job_id}


@app.get("/api/jobs/{job_id}")
async def get_job(job_id: str):
    """Return current status and results for a job."""
    if job_id not in _jobs:
        # Try S3 for jobs that survived a container restart
        if _s3 and S3_BUCKET:
            try:
                resp = _s3.get_object(Bucket=S3_BUCKET, Key=f"jobs/{job_id}/status.json")
                _jobs[job_id] = json.loads(resp["Body"].read())
            except botocore.exceptions.ClientError:
                raise HTTPException(status_code=404, detail="Job not found")
        else:
            raise HTTPException(status_code=404, detail="Job not found")

    return _jobs[job_id]


@app.get("/api/jobs/{job_id}/results/{filename}")
async def download_result(job_id: str, filename: str):
    """Download a result file by name."""
    # Sanitise filename to prevent path traversal
    safe_name = Path(filename).name
    local_path = WORK_DIR / job_id / "output" / safe_name
    if local_path.exists():
        return FileResponse(str(local_path), filename=safe_name)

    if _s3 and S3_BUCKET:
        tmp = tempfile.mktemp(suffix=f"_{safe_name}")
        try:
            _download(f"jobs/{job_id}/output/{safe_name}", tmp)
            return FileResponse(tmp, filename=safe_name)
        except botocore.exceptions.ClientError:
            pass

    raise HTTPException(status_code=404, detail="Result file not found")


@app.get("/api/health")
async def health():
    return {"status": "ok"}


# ---------------------------------------------------------------------------
# Serve static frontend — must be last (catches all remaining paths)
# ---------------------------------------------------------------------------
app.mount("/", StaticFiles(directory=str(PROPHET_DIR / "web" / "static"), html=True), name="static")
