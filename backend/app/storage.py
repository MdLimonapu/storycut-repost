"""JSON project and job files on the local disk."""

from __future__ import annotations

import json
import threading
import uuid
from pathlib import Path

from . import config

_GUARD = threading.Lock()
_LOCKS: dict[str, threading.Lock] = {}


def new_id() -> str:
    return uuid.uuid4().hex


def lock_for(key: str) -> threading.Lock:
    with _GUARD:
        if key not in _LOCKS:
            _LOCKS[key] = threading.Lock()
        return _LOCKS[key]


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def project_dir(project_id: str) -> Path:
    return config.data_dir() / "projects" / project_id


def project_path(project_id: str) -> Path:
    return project_dir(project_id) / "project.json"


def job_path(job_id: str) -> Path:
    return config.data_dir() / "jobs" / f"{job_id}.json"


def load_project(project_id: str) -> dict:
    return read_json(project_path(project_id))


def save_project(project: dict) -> None:
    project_id = project["id"]
    with lock_for(f"project:{project_id}"):
        write_json(project_path(project_id), project)


def load_job(job_id: str) -> dict:
    return read_json(job_path(job_id))


def save_job(job: dict) -> None:
    with lock_for(f"job:{job['id']}"):
        write_json(job_path(job["id"]), job)


def update_project(project_id: str, mutator) -> dict:
    with lock_for(f"project:{project_id}"):
        path = project_path(project_id)
        project = read_json(path)
        mutator(project)
        write_json(path, project)
        return project


def update_job(job_id: str, mutator) -> dict:
    with lock_for(f"job:{job_id}"):
        path = job_path(job_id)
        job = read_json(path)
        mutator(job)
        write_json(path, job)
        return job
