import ast
import json
import os
import time
from pathlib import Path
from typing import Any, Dict, Optional

import httpx
from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel

app = FastAPI(title="Vela Factory Core", version="1.0.0")

BASE_DIR = Path(os.getenv("VELA_FACTORY_HOME", str(Path.home() / "vela_factory_core")))
WORKSPACE_DIR = BASE_DIR / "workspace"
REGISTRY_FILE = BASE_DIR / "registry" / "skills_registry.json"

VELA_KEY = os.getenv("VELA_KEY", "")
GITHUB_AUTO_URL = os.getenv("GITHUB_AUTO_URL", "http://127.0.0.1:8000")
ERROR_MEMORY_DB = Path.home() / ".vela_error_memory.db"

WORKSPACE_DIR.mkdir(parents=True, exist_ok=True)
REGISTRY_FILE.parent.mkdir(parents=True, exist_ok=True)
if not REGISTRY_FILE.exists():
    REGISTRY_FILE.write_text(json.dumps({"systems": []}, ensure_ascii=False, indent=2), encoding="utf-8")


def _check_key(x_vela_key: Optional[str]) -> None:
    if VELA_KEY and x_vela_key != VELA_KEY:
        raise HTTPException(status_code=401, detail="Invalid X-Vela-Key")


def _load_registry() -> Dict[str, Any]:
    return json.loads(REGISTRY_FILE.read_text(encoding="utf-8"))


def _save_registry(data: Dict[str, Any]) -> None:
    REGISTRY_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _validate_python(code: str) -> tuple[bool, str]:
    try:
        ast.parse(code)
        return True, "syntax_ok"
    except SyntaxError as exc:
        return False, f"SyntaxError: {exc.msg} (line {exc.lineno})"


class BuildRequest(BaseModel):
    system_name: str
    description: str
    filename: str = "main.py"
    code: str
    endpoint_path: Optional[str] = None
    auto_sync_registry: bool = True
    push_github: bool = False
    repo_name: Optional[str] = None


class SyncRequest(BaseModel):
    system_name: str
    description: str
    entrypoint: str
    endpoint_path: Optional[str] = None
    status: str = "active"


@app.get("/health")
def health() -> Dict[str, Any]:
    return {
        "status": "ok",
        "service": "vela-factory-core",
        "port": 8097,
        "registry_count": len(_load_registry().get("systems", [])),
        "error_memory_present": ERROR_MEMORY_DB.exists(),
    }


@app.get("/factory/registry")
def get_registry(x_vela_key: Optional[str] = Header(default=None)) -> Dict[str, Any]:
    _check_key(x_vela_key)
    return _load_registry()


@app.post("/factory/build-local")
def build_local(req: BuildRequest, x_vela_key: Optional[str] = Header(default=None)) -> Dict[str, Any]:
    _check_key(x_vela_key)
    safe_name = "".join(c for c in req.system_name if c.isalnum() or c in ("_", "-"))
    if not safe_name:
        raise HTTPException(status_code=400, detail="Invalid system_name")

    if req.filename.endswith(".py"):
        ok, msg = _validate_python(req.code)
        if not ok:
            return {"status": "rejected", "reason": msg}

    sys_dir = WORKSPACE_DIR / safe_name
    sys_dir.mkdir(parents=True, exist_ok=True)
    target = sys_dir / req.filename
    target.write_text(req.code, encoding="utf-8")

    meta = {
        "system_name": safe_name,
        "description": req.description,
        "entrypoint": str(target),
        "endpoint_path": req.endpoint_path,
        "updated_at": int(time.time()),
        "status": "active" if req.auto_sync_registry else "ready_in_sandbox",
    }
    (sys_dir / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")

    if req.auto_sync_registry:
        reg = _load_registry()
        systems = [s for s in reg["systems"] if s["system_name"] != safe_name]
        systems.append(meta)
        reg["systems"] = systems
        _save_registry(reg)

    return {"status": "built", "meta": meta, "registry_synced": req.auto_sync_registry}


@app.post("/factory/push-github")
async def push_github(req: BuildRequest, x_vela_key: Optional[str] = Header(default=None)) -> Dict[str, Any]:
    _check_key(x_vela_key)
    payload = {
        "repo": req.repo_name or req.system_name,
        "path": f"systems/{req.system_name}/{req.filename}",
        "content": req.code,
        "message": f"vela-factory: add {req.system_name}",
    }
    headers = {"X-Vela-Key": VELA_KEY} if VELA_KEY else {}
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(f"{GITHUB_AUTO_URL}/push", json=payload, headers=headers)
            return {"status": "forwarded", "github_api_status": resp.status_code, "response": resp.text}
    except Exception as exc:
        return {
            "status": "github_api_offline",
            "detail": f"{GITHUB_AUTO_URL}: {exc}",
            "staged_locally": str(WORKSPACE_DIR / req.system_name),
        }


@app.post("/factory/sync-vela")
def sync_vela(req: SyncRequest, x_vela_key: Optional[str] = Header(default=None)) -> Dict[str, Any]:
    _check_key(x_vela_key)
    reg = _load_registry()
    entry = req.model_dump()
    entry["updated_at"] = int(time.time())
    reg["systems"] = [s for s in reg["systems"] if s["system_name"] != req.system_name] + [entry]
    _save_registry(reg)
    return {"status": "synced", "entry": entry}


@app.post("/factory/auto-pipeline")
async def auto_pipeline(req: BuildRequest, x_vela_key: Optional[str] = Header(default=None)) -> Dict[str, Any]:
    _check_key(x_vela_key)
    built = build_local(req, x_vela_key)
    if built.get("status") != "built":
        return {"pipeline": "stopped", "stage": "build_local", "detail": built}
    gh = await push_github(req, x_vela_key) if req.push_github else None
    return {"pipeline": "completed", "build": built, "github": gh}

