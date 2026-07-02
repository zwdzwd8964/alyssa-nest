"""Run Nest locally.

    python run.py

Equivalent to: uvicorn nest.web.app:app --host 127.0.0.1 --port 8000
Everything stays on this machine — no cloud, no phone-home.
"""
from __future__ import annotations

import uvicorn

if __name__ == "__main__":
    uvicorn.run("nest.web.app:app", host="127.0.0.1", port=8000, reload=False)
