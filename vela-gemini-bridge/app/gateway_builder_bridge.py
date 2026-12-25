import hashlib
import json
import os
import re
import time
from pathlib import Path
from typing import Any, Dict, Optional

import httpx
from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel

app = FastAPI(title="Vela Gemini Bridge", version="1.0.0")

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
VELA_KEY = os.getenv("VELA_KEY", "")

FACTORY_URL = os.getenv("FACTORY_URL", "http://127.0.0.1:8097")
CRYPTO_URL = os.getenv("CRYPTO_URL", "http://127.0.0.1:8150")
SNAPSHOT_LOG = Path(os.getenv("VELA_SNAPSHOT_LOG", str(Path.home() / ".vela_quantum_snapshots.jsonl")))


def _check_key(x_vela_key: Optional[str]) -> None:
    if VELA_KEY and x_vela_key != VELA_KEY:
        raise HTTPException(status_code=401, detail="Invalid X-Vela-Key")


def _extract_code(text: str) -> str:
    match = re.search(r"```(?:python)?\s*\n(.*?)```", text, re.DOTALL | re.IGNORECASE)
    return match.group(1).strip() if match else text.strip()


class GenerateAndBuildRequest(BaseModel):
    system_name: str
    description: str
    filename: str = "main.py"
    endpoint_path: Optional[str] = None
    push_github: bool = False
    repo_name: Optional[str] = None
    extra_instructions: str = ""


@app.get("/health")
def health() -> Dict[str, Any]:
    return {
        "status": "ok",
        "service": "vela-gemini-bridge",
        "mode": "one_way_outbound_only",
        "factory_url": FACTORY_URL,
        "crypto_url": CRYPTO_URL,
        "model": GEMINI_MODEL,
    }


@app.post("/bridge/gemini-to-factory")
async def gemini_to_factory(
    req: GenerateAndBuildRequest,
    x_vela_key: Optional[str] = Header(default=None),
) -> Dict[str, Any]:
    _check_key(x_vela_key)
    if not GEMINI_API_KEY:
        raise HTTPException(status_code=500, detail="Missing GEMINI_API_KEY")

    prompt = (
        f"Write clean, self-contained {req.filename} for: {req.description}\n"
        f"System name: {req.system_name}\n"
        f"{req.extra_instructions}\n"
        "Return ONLY code inside a single markdown code block. No secrets, no local port callbacks."
    )
    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{GEMINI_MODEL}:generateContent?key={GEMINI_API_KEY}"
    )

    async with httpx.AsyncClient(timeout=45.0) as client:
        g_resp = await client.post(url, json={"contents": [{"parts": [{"text": prompt}]}]})
        if g_resp.status_code != 200:
            raise HTTPException(status_code=502, detail=f"Gemini error: {g_resp.text}")

        raw_text = (
            g_resp.json()
            .get("candidates", [{}])[0]
            .get("content", {})
            .get("parts", [{}])[0]
            .get("text", "")
        )
        code = _extract_code(raw_text)
        if not code:
            raise HTTPException(status_code=422, detail="Gemini returned empty code")

        headers = {"X-Vela-Key": VELA_KEY} if VELA_KEY else {}
        f_resp = await client.post(
            f"{FACTORY_URL}/factory/auto-pipeline",
            headers=headers,
            json={
                "system_name": req.system_name,
                "description": req.description,
                "filename": req.filename,
                "code": code,
                "endpoint_path": req.endpoint_path,
                "auto_sync_registry": True,
                "push_github": req.push_github,
                "repo_name": req.repo_name,
            },
        )
        factory_result = f_resp.json()

        digest = hashlib.sha256(code.encode("utf-8")).hexdigest()
        sig_mode = "sha256_fallback"
        signature = digest
        try:
            s_resp = await client.post(f"{CRYPTO_URL}/sign", json={"digest": digest}, timeout=3.0)
            if s_resp.status_code == 200:
                signature = s_resp.text
                sig_mode = "crypto_8150"
        except Exception:
            pass

        SNAPSHOT_LOG.parent.mkdir(parents=True, exist_ok=True)
        record = {
            "ts": int(time.time()),
            "system_name": req.system_name,
            "sha256": digest,
            "sig_mode": sig_mode,
            "signature": signature,
            "pipeline_status": factory_result.get("pipeline"),
        }
        with SNAPSHOT_LOG.open("a", encoding="utf-8") as fp:
            fp.write(json.dumps(record, ensure_ascii=False) + "\n")

    return {"status": "ok", "snapshot": record, "factory": factory_result}

