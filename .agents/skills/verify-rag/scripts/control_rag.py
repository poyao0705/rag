#!/usr/bin/env python3
import argparse
import dataclasses
import hashlib
import http.client
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlparse

SAFE_TOKEN_RE = re.compile(r"^[A-Za-z0-9._-]+$")
CITE_RE = re.compile(r"\[cite:([^\]]*)\]")
EXPECTED_ACT_VERSIONS = ("consolidated", "original")
EXPECTED_MCP_TOOLS = ("classify_ai_risk", "get_provision", "search_ai_act")
VALID_RISK_CATEGORIES = ("prohibited", "high_risk", "limited_risk", "minimal_risk")

SCRIPT_PATH = Path(__file__).resolve()
REPO_ROOT = SCRIPT_PATH.parents[4]
BACKEND_ROOT = REPO_ROOT / "backend"
SOURCE_DIRS = (
    BACKEND_ROOT / "packages",
    BACKEND_ROOT / "services",
    BACKEND_ROOT / "jobs",
)
VENV_PYTHON = BACKEND_ROOT / ".venv" / "bin" / "python"
POLL_EVENT = threading.Event()


class HarnessError(RuntimeError):
    pass


@dataclasses.dataclass(frozen=True)
class InstanceState:
    run_id: str
    repo_root: str
    git_head: str
    code_fingerprint: str
    mcp_pid: int
    api_pid: int
    mcp_port: int
    api_port: int
    mcp_url: str
    api_url: str
    scratch_dir: str
    artifact_dir: str
    started_at_unix: float


@dataclasses.dataclass(frozen=True)
class CorpusSnapshot:
    db_ok: bool
    env_id: str
    alembic_versions: list[str]
    alembic_heads: list[str]
    alembic_at_head: bool
    acts: list[dict[str, object]]
    provision_breakdown: list[dict[str, object]]
    provision_count: int
    chunk_count: int
    embedded_chunk_count: int
    error: str | None = None


@dataclasses.dataclass(frozen=True)
class DoctorReport:
    ok: bool
    run_id: str
    git_head_started: str
    git_head_current: str
    git_head_matches: bool
    code_fingerprint_started: str
    code_fingerprint_current: str
    code_fingerprint_matches: bool
    mcp_process_alive: bool
    api_process_alive: bool
    mcp_url: str
    api_url: str
    artifact_dir: str
    corpus: CorpusSnapshot
    mcp_tools: list[str]
    api_health_status: int | None
    api_health_body: dict[str, object] | None
    problems: list[str]


def validate_run_id(raw: str) -> str:
    cleaned = raw.strip()
    if not cleaned or cleaned in {".", ".."} or not SAFE_TOKEN_RE.match(cleaned):
        raise HarnessError(
            f"Invalid --run-id {raw!r}. Use letters, digits, '.', '_', or '-' only."
        )
    return cleaned


def validate_artifact_segments(raw: str) -> tuple[str, ...]:
    parts = [seg for seg in raw.strip().split("/") if seg]
    if not parts:
        raise HarnessError("Artifact relative path must not be empty.")
    for seg in parts:
        if seg in {".", ".."} or not SAFE_TOKEN_RE.match(seg):
            raise HarnessError(
                f"Invalid artifact path segment {seg!r}. "
                "Use relative segments with letters, digits, '.', '_', or '-'."
            )
    return tuple(parts)


def cache_root() -> Path:
    return Path.home() / ".cache" / "rag-verify"


def scratch_dir_for(run_id: str) -> Path:
    return cache_root() / "runs" / validate_run_id(run_id)


def artifact_dir_for(run_id: str) -> Path:
    return cache_root() / "artifacts" / validate_run_id(run_id)


def state_path_for(run_id: str) -> Path:
    return scratch_dir_for(run_id) / "state.json"


def parse_int(val: object, label: str = "value") -> int:
    if isinstance(val, bool):
        raise HarnessError(f"Expected integer for {label}, got boolean.")
    if isinstance(val, int):
        return val
    if isinstance(val, (float, str)):
        try:
            return int(val)
        except ValueError as exc:
            raise HarnessError(f"Invalid integer for {label}: {val!r}.") from exc
    raise HarnessError(f"Invalid integer for {label}: {val!r}.")


def parse_float(val: object, label: str = "value") -> float:
    if isinstance(val, bool):
        raise HarnessError(f"Expected float for {label}, got boolean.")
    if isinstance(val, float):
        return val
    if isinstance(val, int):
        return val * 1.0
    if isinstance(val, str):
        try:
            return float(val)
        except ValueError as exc:
            raise HarnessError(f"Invalid float for {label}: {val!r}.") from exc
    raise HarnessError(f"Invalid float for {label}: {val!r}.")


def try_positive_int(raw: str) -> int | None:
    if not (raw.isascii() and raw.isdigit()):
        return None
    try:
        parsed = int(raw)
    except ValueError:
        return None
    return parsed if parsed > 0 else None


def parse_json_object(raw_text: str, label: str) -> dict[str, object]:
    try:
        loaded = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise HarnessError(f"Invalid JSON in {label}: {exc}") from exc
    if not isinstance(loaded, dict):
        raise HarnessError(f"Expected JSON object in {label}.")
    return {str(k): v for k, v in loaded.items()}


def remove_tree(path: Path) -> None:
    try:
        shutil.rmtree(path)
    except FileNotFoundError:
        return
    except OSError as exc:
        raise HarnessError(f"Failed to remove {path}: {exc}") from exc


def require_venv_python() -> Path:
    if not VENV_PYTHON.is_file():
        raise HarnessError(
            f"Missing Python environment at {VENV_PYTHON}. "
            "Run `uv --directory backend sync` first."
        )
    return VENV_PYTHON


def current_git_head() -> str:
    res = subprocess.run(
        ["git", "-C", str(REPO_ROOT), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode != 0:
        return "unknown"
    return res.stdout.strip()


def compute_code_fingerprint() -> str:
    digest = hashlib.sha256()
    py_files = sorted(
        p
        for src_dir in SOURCE_DIRS
        if src_dir.is_dir()
        for p in src_dir.rglob("*.py")
        if ".venv" not in p.parts
        and "__pycache__" not in p.parts
        and "tests" not in p.parts
    )
    for path in py_files:
        rel = path.relative_to(REPO_ROOT).as_posix()
        digest.update(rel.encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()[:16]


def reserve_port(exclude: set[int] | None = None) -> int:
    blocked = exclude or set()
    for _ in range(32):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", 0))
            _, port = sock.getsockname()
            if isinstance(port, int) and port not in blocked:
                return port
    raise HarnessError("Could not allocate a free localhost TCP port.")


def save_state(state: InstanceState) -> None:
    root = cache_root().resolve()
    state_file = state_path_for(state.run_id).resolve()
    if root not in state_file.parents:
        raise HarnessError(f"State file must reside inside {root}.")
    state_file.parent.mkdir(parents=True, exist_ok=True)
    serialized = json.dumps(dataclasses.asdict(state), indent=2) + "\n"
    try:
        with state_file.open("w", encoding="utf-8") as handle:
            handle.write(serialized)
    except OSError as exc:
        raise HarnessError(f"Failed to write {state_file}: {exc}") from exc


def load_state(run_id: str) -> InstanceState:
    spath = state_path_for(run_id)
    if not spath.is_file():
        raise HarnessError(
            f"No active state found at {spath}. "
            f"Run `{SCRIPT_PATH} launch --run-id {run_id}` first."
        )
    try:
        raw_text = spath.read_text(encoding="utf-8")
    except OSError as exc:
        raise HarnessError(f"Failed to read {spath}: {exc}") from exc
    raw = parse_json_object(raw_text, str(spath))
    return InstanceState(
        run_id=str(raw.get("run_id", "")),
        repo_root=str(raw.get("repo_root", "")),
        git_head=str(raw.get("git_head", "")),
        code_fingerprint=str(raw.get("code_fingerprint", "")),
        mcp_pid=parse_int(raw.get("mcp_pid"), "mcp_pid"),
        api_pid=parse_int(raw.get("api_pid"), "api_pid"),
        mcp_port=parse_int(raw.get("mcp_port"), "mcp_port"),
        api_port=parse_int(raw.get("api_port"), "api_port"),
        mcp_url=str(raw.get("mcp_url", "")),
        api_url=str(raw.get("api_url", "")),
        scratch_dir=str(raw.get("scratch_dir", "")),
        artifact_dir=str(raw.get("artifact_dir", "")),
        started_at_unix=parse_float(raw.get("started_at_unix"), "started_at_unix"),
    )


def pid_command(pid: int) -> str | None:
    if pid <= 0:
        return None
    res = subprocess.run(
        ["ps", "-p", str(pid), "-o", "command="],
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode != 0:
        return None
    cmd = res.stdout.strip()
    return cmd if cmd else None


def _command_matches_port(cmd: str, token: str, port: int) -> bool:
    return token in cmd and bool(re.search(rf"(?:^|\s)--port\s+{port}(?:\s|$)", cmd))


def is_owned_process(pid: int, token: str, port: int) -> bool:
    cmd = pid_command(pid)
    if cmd is None:
        return False
    return _command_matches_port(cmd, token, port)


def terminate_owned_pid(pid: int, token: str, port: int) -> dict[str, object]:
    cmd = pid_command(pid)
    if cmd is None:
        return {"pid": pid, "status": "already_exited"}
    if not _command_matches_port(cmd, token, port):
        return {
            "pid": pid,
            "status": "skipped_unowned_pid",
            "observed_command": cmd,
        }
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        return {"pid": pid, "status": "already_exited"}

    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        if pid_command(pid) is None:
            return {"pid": pid, "status": "terminated"}
        POLL_EVENT.wait(0.05)

    try:
        os.kill(pid, signal.SIGKILL)
    except ProcessLookupError:
        return {"pid": pid, "status": "terminated"}
    POLL_EVENT.wait(0.05)
    return {"pid": pid, "status": "killed"}


def write_artifact(
    run_id: str,
    relpath: str | None,
    payload: dict[str, object],
) -> str | None:
    if relpath is None:
        return None
    base_dir = artifact_dir_for(run_id).resolve()
    segments = validate_artifact_segments(relpath)
    target = base_dir.joinpath(*segments).resolve()
    if base_dir not in target.parents:
        raise HarnessError(f"Artifact target must reside inside {base_dir}.")
    target.parent.mkdir(parents=True, exist_ok=True)
    serialized = json.dumps(payload, indent=2) + "\n"
    try:
        with target.open("w", encoding="utf-8") as handle:
            handle.write(serialized)
    except OSError as exc:
        raise HarnessError(f"Failed to write artifact {target}: {exc}") from exc
    return str(target)


def emit_json(payload: dict[str, object], *, exit_code: int = 0) -> int:
    sys.stdout.write(json.dumps(payload, indent=2) + "\n")
    sys.stdout.flush()
    return exit_code


def run_api_helper(code: str, payload: dict[str, object]) -> dict[str, object]:
    python_bin = require_venv_python()
    res = subprocess.run(
        [str(python_bin), "-c", code],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        check=False,
    )
    if res.returncode != 0:
        detail = res.stderr.strip() or res.stdout.strip()
        raise HarnessError(
            f"Helper subprocess failed (exit {res.returncode}): {detail}"
        )
    return parse_json_object(res.stdout, "helper subprocess stdout")


DB_INSPECT_SNIPPET = """
import asyncio, json, sys
from alembic.script import ScriptDirectory
from sqlalchemy import text
from rag_core.config import settings
from rag_core.db import create_db_engine

req = json.loads(sys.stdin.read())
cite_ids = [int(x) for x in req.get("cite_ids", [])]

async def main() -> dict[str, object]:
    heads = list(ScriptDirectory("backend/migrations").get_heads())
    engine = create_db_engine()
    try:
        async with engine.connect() as conn:
            ver_rows = (
                await conn.execute(text("SELECT version_num FROM alembic_version"))
            ).scalars().all()
            alembic_versions = [str(v) for v in ver_rows]
            act_rows = (
                await conn.execute(
                    text(
                        "SELECT id, version, celex_id, content_hash, src_url "
                        "FROM acts ORDER BY version"
                    )
                )
            ).mappings().all()
            acts = [dict(r) for r in act_rows]
            prov_rows = (
                await conn.execute(
                    text(
                        "SELECT a.version AS version, p.section_type AS section_type, "
                        "COUNT(*)::int AS count "
                        "FROM provisions p JOIN acts a ON p.act_id = a.id "
                        "GROUP BY a.version, p.section_type "
                        "ORDER BY a.version, p.section_type"
                    )
                )
            ).mappings().all()
            breakdown = [dict(r) for r in prov_rows]
            prov_total = sum(int(r["count"]) for r in breakdown)
            chunk_total = int(
                (await conn.execute(text("SELECT COUNT(*)::int FROM chunks"))).scalar_one()
            )
            embedded_chunk_total = int(
                (
                    await conn.execute(
                        text("SELECT COUNT(*)::int FROM chunks WHERE embedding IS NOT NULL")
                    )
                ).scalar_one()
            )
            resolved_cites: dict[str, dict[str, object]] = {}
            if cite_ids:
                crows = (
                    await conn.execute(
                        text(
                            "SELECT p.id AS provision_id, p.eli_id AS eli_id, "
                            "p.section_type AS section_type, p.title AS title, "
                            "a.version AS document_version "
                            "FROM provisions p JOIN acts a ON p.act_id = a.id "
                            "WHERE p.id = ANY(:ids) ORDER BY p.id"
                        ),
                        {"ids": cite_ids},
                    )
                ).mappings().all()
                for crow in crows:
                    resolved_cites[str(crow["provision_id"])] = dict(crow)
            return {
                "db_ok": True,
                "env_id": settings.env_id,
                "alembic_versions": alembic_versions,
                "alembic_heads": heads,
                "alembic_at_head": bool(heads) and alembic_versions == heads,
                "acts": acts,
                "provision_breakdown": breakdown,
                "provision_count": prov_total,
                "chunk_count": chunk_total,
                "embedded_chunk_count": embedded_chunk_total,
                "resolved_citations": resolved_cites,
                "error": None,
            }
    except Exception as exc:
        return {
            "db_ok": False,
            "env_id": settings.env_id,
            "alembic_versions": [],
            "alembic_heads": heads,
            "alembic_at_head": False,
            "acts": [],
            "provision_breakdown": [],
            "provision_count": 0,
            "chunk_count": 0,
            "embedded_chunk_count": 0,
            "resolved_citations": {},
            "error": f"{type(exc).__name__}: {exc}",
        }
    finally:
        await engine.dispose()

sys.stdout.write(json.dumps(asyncio.run(main())))
"""


MCP_DRIVER_SNIPPET = """
import asyncio, json, sys
from fastmcp import Client
from fastmcp.exceptions import ToolError
from mcp.shared.exceptions import MCPError

req = json.loads(sys.stdin.read())
mcp_url = str(req["mcp_url"])
op = str(req["op"])
tool_name = req.get("tool_name")
tool_args = req.get("tool_args") or {}

async def main() -> dict[str, object]:
    try:
        async with Client(mcp_url) as client:
            if op == "list_tools":
                tools = await client.list_tools()
                return {
                    "ok": True,
                    "tools": [
                        {
                            "name": t.name,
                            "description": t.description,
                            "inputSchema": t.input_schema,
                        }
                        for t in tools
                    ],
                }
            result = await client.call_tool(str(tool_name), dict(tool_args))
            structured = result.structured_content
            text_blocks = [
                getattr(part, "text", str(part)) for part in (result.content or [])
            ]
            return {
                "ok": True,
                "is_error": False,
                "structured_content": structured,
                "text_content": text_blocks,
            }
    except (ToolError, MCPError) as exc:
        return {
            "ok": False,
            "is_error": True,
            "error_type": type(exc).__name__,
            "error": str(exc),
        }
    except Exception as exc:
        return {
            "ok": False,
            "is_error": False,
            "error_type": type(exc).__name__,
            "error": str(exc),
        }

sys.stdout.write(json.dumps(asyncio.run(main())))
"""


def inspect_corpus(
    cite_ids: list[int] | None = None,
) -> tuple[CorpusSnapshot, dict[str, object]]:
    raw = run_api_helper(DB_INSPECT_SNIPPET, {"cite_ids": cite_ids or []})
    alembic_versions = [str(v) for v in _list_of_obj(raw.get("alembic_versions"))]
    alembic_heads = [str(v) for v in _list_of_obj(raw.get("alembic_heads"))]
    acts = [_dict_str_obj(item) for item in _list_of_obj(raw.get("acts"))]
    breakdown = [
        _dict_str_obj(item) for item in _list_of_obj(raw.get("provision_breakdown"))
    ]
    err_val = raw.get("error")
    snapshot = CorpusSnapshot(
        db_ok=bool(raw.get("db_ok")),
        env_id=str(raw.get("env_id", "unknown")),
        alembic_versions=alembic_versions,
        alembic_heads=alembic_heads,
        alembic_at_head=bool(raw.get("alembic_at_head")),
        acts=acts,
        provision_breakdown=breakdown,
        provision_count=parse_int(raw.get("provision_count", 0), "provision_count"),
        chunk_count=parse_int(raw.get("chunk_count", 0), "chunk_count"),
        embedded_chunk_count=parse_int(
            raw.get("embedded_chunk_count", 0), "embedded_chunk_count"
        ),
        error=str(err_val) if err_val is not None else None,
    )
    resolved = _dict_str_obj(raw.get("resolved_citations"))
    return snapshot, resolved


def _list_of_obj(val: object) -> list[object]:
    if isinstance(val, list):
        return list(val)
    return []


def _dict_str_obj(val: object) -> dict[str, object]:
    if isinstance(val, dict):
        return {str(k): v for k, v in val.items()}
    return {}


def http_get_json(
    api_url: str,
    path: str,
    *,
    timeout: float = 10.0,
) -> tuple[int, dict[str, str], dict[str, object] | None, str]:
    parsed = urlparse(api_url)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or 8000
    conn = http.client.HTTPConnection(host, port, timeout=timeout)
    try:
        conn.request("GET", path)
        resp = conn.getresponse()
        raw_text = resp.read().decode("utf-8", errors="replace")
        headers = {k.lower(): v for k, v in resp.getheaders()}
        body_obj: dict[str, object] | None = None
        try:
            loaded = json.loads(raw_text)
            if isinstance(loaded, dict):
                body_obj = {str(k): v for k, v in loaded.items()}
        except json.JSONDecodeError:
            body_obj = None
        return resp.status, headers, body_obj, raw_text
    finally:
        conn.close()


def spawn_mcp_process(mcp_port: int, log_path: Path) -> subprocess.Popen[bytes]:
    python_bin = require_venv_python()
    try:
        log_handle = log_path.open("ab")
    except OSError as exc:
        raise HarnessError(f"Cannot open log {log_path}: {exc}") from exc
    try:
        return subprocess.Popen(
            [
                str(python_bin),
                "-m",
                "mcp_server.server",
                "--host",
                "127.0.0.1",
                "--port",
                str(mcp_port),
                "--path",
                "/mcp",
            ],
            cwd=str(REPO_ROOT),
            env={**os.environ},
            stdout=log_handle,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    finally:
        log_handle.close()


def spawn_api_process(
    api_port: int,
    mcp_url: str,
    log_path: Path,
) -> subprocess.Popen[bytes]:
    python_bin = require_venv_python()
    try:
        log_handle = log_path.open("ab")
    except OSError as exc:
        raise HarnessError(f"Cannot open log {log_path}: {exc}") from exc
    try:
        return subprocess.Popen(
            [
                str(python_bin),
                "-m",
                "uvicorn",
                "web_api.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(api_port),
            ],
            cwd=str(REPO_ROOT),
            env={**os.environ, "MCP_SERVER_URL": mcp_url},
            stdout=log_handle,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    finally:
        log_handle.close()


def tail_file(path: Path, max_chars: int = 1500) -> str:
    if not path.is_file():
        return ""
    try:
        return path.read_text(encoding="utf-8", errors="replace")[-max_chars:].strip()
    except OSError:
        return ""


def wait_for_mcp_ready(
    proc: subprocess.Popen[bytes],
    mcp_url: str,
    log_path: Path,
    *,
    timeout_s: float = 20.0,
) -> list[str]:
    deadline = time.monotonic() + timeout_s
    last_err = ""
    while time.monotonic() < deadline:
        rc = proc.poll()
        if rc is not None:
            raise HarnessError(
                f"FastMCP exited early (code={rc}). Log tail:\n{tail_file(log_path)}"
            )
        res = run_api_helper(
            MCP_DRIVER_SNIPPET,
            {"mcp_url": mcp_url, "op": "list_tools"},
        )
        if bool(res.get("ok")):
            tools = [
                str(_dict_str_obj(t).get("name", ""))
                for t in _list_of_obj(res.get("tools"))
            ]
            return sorted(t for t in tools if t)
        last_err = str(res.get("error", ""))
        POLL_EVENT.wait(0.2)
    raise HarnessError(
        f"Timed out waiting {timeout_s:.1f}s for FastMCP at {mcp_url} ({last_err}). "
        f"Log tail:\n{tail_file(log_path)}"
    )


def wait_for_api_ready(
    proc: subprocess.Popen[bytes],
    api_url: str,
    log_path: Path,
    *,
    timeout_s: float = 20.0,
) -> dict[str, object]:
    deadline = time.monotonic() + timeout_s
    last_err = ""
    while time.monotonic() < deadline:
        rc = proc.poll()
        if rc is not None:
            raise HarnessError(
                f"FastAPI exited early (code={rc}). Log tail:\n{tail_file(log_path)}"
            )
        try:
            status, _, body, raw_text = http_get_json(api_url, "/health", timeout=3.0)
            if (
                status == 200
                and body is not None
                and body.get("mcp_ok") is True
                and body.get("db_ok") is True
            ):
                return body
            last_err = f"HTTP {status}: {raw_text}"
        except OSError as exc:
            last_err = f"{type(exc).__name__}: {exc}"
        POLL_EVENT.wait(0.2)
    raise HarnessError(
        f"Timed out waiting {timeout_s:.1f}s for FastAPI /health at {api_url} "
        f"({last_err}). Log tail:\n{tail_file(log_path)}"
    )


def cmd_launch(args: argparse.Namespace) -> int:
    run_id = validate_run_id(str(args.run_id))
    spath = state_path_for(run_id)
    if spath.is_file():
        existing = load_state(run_id)
        mcp_live = is_owned_process(
            existing.mcp_pid, "mcp_server.server", existing.mcp_port
        )
        api_live = is_owned_process(existing.api_pid, "uvicorn", existing.api_port)
        if mcp_live or api_live:
            raise HarnessError(
                f"Run {run_id!r} is already active (mcp_alive={mcp_live}, "
                f"api_alive={api_live}). Run `doctor --run-id {run_id}` or "
                f"`cleanup --run-id {run_id}` instead of double-launching."
            )
        remove_tree(Path(existing.scratch_dir))

    snapshot, _ = inspect_corpus()
    if not snapshot.db_ok:
        raise HarnessError(
            f"ParadeDB is unreachable ({snapshot.error}). "
            "Start it with `docker compose up -d paradedb`."
        )
    if not snapshot.alembic_at_head:
        raise HarnessError(
            f"Database migrations are not at head "
            f"(current={snapshot.alembic_versions}, heads={snapshot.alembic_heads}). "
            "Run `uv --directory backend/migrations run alembic upgrade head`."
        )
    act_versions = sorted(str(a.get("version", "")) for a in snapshot.acts)
    if tuple(act_versions) != EXPECTED_ACT_VERSIONS or snapshot.chunk_count == 0:
        raise HarnessError(
            f"Corpus is incomplete (acts={act_versions}, "
            f"chunks={snapshot.chunk_count}). "
            "Seed it with `uv --directory backend run python -m ingest.ingest`."
        )

    sdir = scratch_dir_for(run_id)
    adir = artifact_dir_for(run_id)
    sdir.mkdir(parents=True, exist_ok=True)
    adir.mkdir(parents=True, exist_ok=True)

    mcp_port = reserve_port()
    api_port = reserve_port(exclude={mcp_port})
    mcp_url = f"http://127.0.0.1:{mcp_port}/mcp"
    api_url = f"http://127.0.0.1:{api_port}"
    mcp_log = sdir / "mcp.log"
    api_log = sdir / "api.log"

    mcp_proc: subprocess.Popen[bytes] | None = None
    api_proc: subprocess.Popen[bytes] | None = None
    try:
        mcp_proc = spawn_mcp_process(mcp_port, mcp_log)
        mcp_tools = wait_for_mcp_ready(mcp_proc, mcp_url, mcp_log)
        api_proc = spawn_api_process(api_port, mcp_url, api_log)
        health_body = wait_for_api_ready(api_proc, api_url, api_log)

        state = InstanceState(
            run_id=run_id,
            repo_root=str(REPO_ROOT),
            git_head=current_git_head(),
            code_fingerprint=compute_code_fingerprint(),
            mcp_pid=mcp_proc.pid,
            api_pid=api_proc.pid,
            mcp_port=mcp_port,
            api_port=api_port,
            mcp_url=mcp_url,
            api_url=api_url,
            scratch_dir=str(sdir),
            artifact_dir=str(adir),
            started_at_unix=round(time.time(), 3),
        )
        save_state(state)
        return emit_json(
            {
                "ok": True,
                "instance": dataclasses.asdict(state),
                "mcp_tools": mcp_tools,
                "health": health_body,
            }
        )
    except Exception:
        if api_proc is not None:
            terminate_owned_pid(api_proc.pid, "uvicorn", api_port)
        if mcp_proc is not None:
            terminate_owned_pid(mcp_proc.pid, "mcp_server.server", mcp_port)
        remove_tree(sdir)
        raise


def build_doctor_report(state: InstanceState) -> DoctorReport:
    problems: list[str] = []
    head_now = current_git_head()
    head_matches = head_now == state.git_head
    if not head_matches:
        problems.append(
            f"Stale checkout HEAD: instance started at {state.git_head}, "
            f"current HEAD is {head_now}. Relaunch."
        )

    fp_now = compute_code_fingerprint()
    fp_matches = not state.code_fingerprint or fp_now == state.code_fingerprint
    if not fp_matches:
        problems.append(
            f"Stale working-tree code: instance started with code fingerprint "
            f"{state.code_fingerprint}, current is {fp_now}. Relaunch."
        )

    mcp_alive = is_owned_process(state.mcp_pid, "mcp_server.server", state.mcp_port)
    if not mcp_alive:
        problems.append(
            f"FastMCP PID {state.mcp_pid} on port {state.mcp_port} is not running."
        )

    api_alive = is_owned_process(state.api_pid, "uvicorn", state.api_port)
    if not api_alive:
        problems.append(
            f"FastAPI PID {state.api_pid} on port {state.api_port} is not running."
        )

    corpus, _ = inspect_corpus()
    if not corpus.db_ok:
        problems.append(f"ParadeDB check failed: {corpus.error}")
    elif not corpus.alembic_at_head:
        problems.append(
            f"Alembic not at head: {corpus.alembic_versions} != {corpus.alembic_heads}"
        )
    else:
        versions = sorted(str(a.get("version", "")) for a in corpus.acts)
        if tuple(versions) != EXPECTED_ACT_VERSIONS:
            problems.append(
                f"Expected act versions {list(EXPECTED_ACT_VERSIONS)}, found {versions}."
            )
        if corpus.chunk_count == 0:
            problems.append("chunks table is empty.")

    mcp_tools: list[str] = []
    if mcp_alive:
        mcp_res = run_api_helper(
            MCP_DRIVER_SNIPPET,
            {"mcp_url": state.mcp_url, "op": "list_tools"},
        )
        if bool(mcp_res.get("ok")):
            mcp_tools = sorted(
                str(_dict_str_obj(t).get("name", ""))
                for t in _list_of_obj(mcp_res.get("tools"))
                if _dict_str_obj(t).get("name")
            )
            if tuple(mcp_tools) != EXPECTED_MCP_TOOLS:
                problems.append(
                    f"Expected MCP tools {list(EXPECTED_MCP_TOOLS)}, found {mcp_tools}."
                )
        else:
            problems.append(f"FastMCP list_tools failed: {mcp_res.get('error')}")

    health_status: int | None = None
    health_body: dict[str, object] | None = None
    if api_alive:
        try:
            health_status, _, health_body, raw_text = http_get_json(
                state.api_url, "/health", timeout=5.0
            )
            if health_status != 200 or not (
                health_body
                and health_body.get("mcp_ok") is True
                and health_body.get("db_ok") is True
            ):
                problems.append(f"GET /health returned {health_status}: {raw_text}")
        except OSError as exc:
            problems.append(f"GET /health request failed: {type(exc).__name__}: {exc}")

    return DoctorReport(
        ok=len(problems) == 0,
        run_id=state.run_id,
        git_head_started=state.git_head,
        git_head_current=head_now,
        git_head_matches=head_matches,
        code_fingerprint_started=state.code_fingerprint,
        code_fingerprint_current=fp_now,
        code_fingerprint_matches=fp_matches,
        mcp_process_alive=mcp_alive,
        api_process_alive=api_alive,
        mcp_url=state.mcp_url,
        api_url=state.api_url,
        artifact_dir=state.artifact_dir,
        corpus=corpus,
        mcp_tools=mcp_tools,
        api_health_status=health_status,
        api_health_body=health_body,
        problems=problems,
    )


def cmd_doctor(args: argparse.Namespace) -> int:
    state = load_state(str(args.run_id))
    report = build_doctor_report(state)
    payload = dataclasses.asdict(report)
    saved = write_artifact(state.run_id, args.artifact, payload)
    if saved is not None:
        payload["artifact_path"] = saved
    return emit_json(payload, exit_code=0 if report.ok else 1)


def cmd_health(args: argparse.Namespace) -> int:
    state = load_state(str(args.run_id))
    expected: int | None = args.expect_status
    try:
        status, headers, body, raw_text = http_get_json(
            state.api_url, "/health", timeout=10.0
        )
    except (OSError, http.client.HTTPException) as exc:
        payload: dict[str, object] = {
            "ok": False,
            "url": f"{state.api_url}/health",
            "status_code": None,
            "expected_status": expected,
            "x_request_id": None,
            "content_type": None,
            "body": None,
            "error": f"{type(exc).__name__}: {exc}",
        }
        saved = write_artifact(state.run_id, args.artifact, payload)
        if saved is not None:
            payload["artifact_path"] = saved
        return emit_json(payload, exit_code=1)

    matched = expected is None or status == expected
    payload = {
        "ok": matched,
        "url": f"{state.api_url}/health",
        "status_code": status,
        "expected_status": expected,
        "x_request_id": headers.get("x-request-id"),
        "content_type": headers.get("content-type"),
        "body": body if body is not None else raw_text,
    }
    saved = write_artifact(state.run_id, args.artifact, payload)
    if saved is not None:
        payload["artifact_path"] = saved
    return emit_json(payload, exit_code=0 if matched else 1)


def cmd_provision_http(args: argparse.Namespace) -> int:
    state = load_state(str(args.run_id))
    raw_id = str(args.provision_id)
    expected: int = int(args.expect_status)
    path = f"/api/provisions/{raw_id}"
    try:
        status, headers, body, raw_text = http_get_json(
            state.api_url, path, timeout=10.0
        )
    except (OSError, http.client.HTTPException) as exc:
        payload: dict[str, object] = {
            "ok": False,
            "url": f"{state.api_url}{path}",
            "provision_id": raw_id,
            "status_code": None,
            "expected_status": expected,
            "x_request_id": None,
            "content_type": None,
            "body": None,
            "error": f"{type(exc).__name__}: {exc}",
        }
        saved = write_artifact(state.run_id, args.artifact, payload)
        if saved is not None:
            payload["artifact_path"] = saved
        return emit_json(payload, exit_code=1)

    matched = status == expected
    eli_id: object = None
    content_length: int | None = None
    citation: object = None
    if status == 200 and isinstance(body, dict):
        eli_id = body.get("eli_id")
        content = body.get("content")
        citation = body.get("citation")
        if isinstance(content, str):
            content_length = len(content)
        matched = (
            matched
            and isinstance(eli_id, str)
            and bool(eli_id)
            and content_length is not None
            and content_length > 0
            and isinstance(citation, dict)
            and str(citation.get("provision_id")) == raw_id
        )

    payload = {
        "ok": matched,
        "url": f"{state.api_url}{path}",
        "provision_id": raw_id,
        "status_code": status,
        "expected_status": expected,
        "x_request_id": headers.get("x-request-id"),
        "content_type": headers.get("content-type"),
        "eli_id": eli_id,
        "content_length": content_length,
        "citation": citation,
        "body": body if body is not None else raw_text,
    }
    saved = write_artifact(state.run_id, args.artifact, payload)
    if saved is not None:
        payload["artifact_path"] = saved
    return emit_json(payload, exit_code=0 if matched else 1)


def cmd_stop_mcp(args: argparse.Namespace) -> int:
    state = load_state(str(args.run_id))
    outcome = terminate_owned_pid(state.mcp_pid, "mcp_server.server", state.mcp_port)
    return emit_json(
        {
            "ok": True,
            "run_id": state.run_id,
            "mcp_port": state.mcp_port,
            "result": outcome,
        }
    )


def cmd_start_mcp(args: argparse.Namespace) -> int:
    state = load_state(str(args.run_id))
    if is_owned_process(state.mcp_pid, "mcp_server.server", state.mcp_port):
        return emit_json(
            {
                "ok": True,
                "run_id": state.run_id,
                "mcp_pid": state.mcp_pid,
                "status": "already_running",
            }
        )
    mcp_log = Path(state.scratch_dir) / "mcp.log"
    proc = spawn_mcp_process(state.mcp_port, mcp_log)
    tools = wait_for_mcp_ready(proc, state.mcp_url, mcp_log)
    updated = dataclasses.replace(state, mcp_pid=proc.pid)
    save_state(updated)
    return emit_json(
        {
            "ok": True,
            "run_id": updated.run_id,
            "mcp_pid": updated.mcp_pid,
            "mcp_url": updated.mcp_url,
            "mcp_tools": tools,
        }
    )


def cmd_restart_api(args: argparse.Namespace) -> int:
    state = load_state(str(args.run_id))
    stopped = terminate_owned_pid(state.api_pid, "uvicorn", state.api_port)
    api_log = Path(state.scratch_dir) / "api.log"
    proc = spawn_api_process(state.api_port, state.mcp_url, api_log)
    health_body = wait_for_api_ready(proc, state.api_url, api_log)
    updated = dataclasses.replace(
        state,
        api_pid=proc.pid,
        git_head=current_git_head(),
        code_fingerprint=compute_code_fingerprint(),
    )
    save_state(updated)
    return emit_json(
        {
            "ok": True,
            "run_id": updated.run_id,
            "previous_api": stopped,
            "api_pid": updated.api_pid,
            "api_url": updated.api_url,
            "health": health_body,
        }
    )


def cmd_mcp_tools(args: argparse.Namespace) -> int:
    state = load_state(str(args.run_id))
    res = run_api_helper(
        MCP_DRIVER_SNIPPET,
        {"mcp_url": state.mcp_url, "op": "list_tools"},
    )
    ok = bool(res.get("ok"))
    payload: dict[str, object] = {
        "ok": ok,
        "mcp_url": state.mcp_url,
        "tools": res.get("tools", []),
        "error": res.get("error"),
    }
    saved = write_artifact(state.run_id, args.artifact, payload)
    if saved is not None:
        payload["artifact_path"] = saved
    return emit_json(payload, exit_code=0 if ok else 1)


def _extract_chunk_list(structured: object) -> list[dict[str, object]]:
    if isinstance(structured, list):
        return [_dict_str_obj(item) for item in structured]
    if isinstance(structured, dict):
        inner = structured.get("result")
        if isinstance(inner, list):
            return [_dict_str_obj(item) for item in inner]
    return []


def cmd_search(args: argparse.Namespace) -> int:
    state = load_state(str(args.run_id))
    tool_args: dict[str, object] = {"query": str(args.query)}
    if args.document_version is not None:
        tool_args["document_version"] = str(args.document_version)
    if args.section_type is not None:
        tool_args["section_type"] = str(args.section_type)
    if args.chapter_number is not None:
        tool_args["chapter_number"] = str(args.chapter_number)

    res = run_api_helper(
        MCP_DRIVER_SNIPPET,
        {
            "mcp_url": state.mcp_url,
            "op": "call_tool",
            "tool_name": "search_ai_act",
            "tool_args": tool_args,
        },
    )
    expect_error = bool(args.expect_error)
    call_ok = bool(res.get("ok"))
    if expect_error:
        passed = not call_ok and bool(res.get("is_error"))
        payload: dict[str, object] = {
            "ok": passed,
            "tool": "search_ai_act",
            "args": tool_args,
            "expected_error": True,
            "error_type": res.get("error_type"),
            "error": res.get("error"),
        }
    else:
        chunks = _extract_chunk_list(res.get("structured_content"))
        versions = sorted(
            {
                str(_dict_str_obj(c.get("citation")).get("document_version", ""))
                for c in chunks
                if _dict_str_obj(c.get("citation")).get("document_version")
            }
        )
        sections = sorted(
            {
                str(_dict_str_obj(c.get("citation")).get("section_type", ""))
                for c in chunks
                if _dict_str_obj(c.get("citation")).get("section_type")
            }
        )
        passed = call_ok
        payload = {
            "ok": passed,
            "tool": "search_ai_act",
            "args": tool_args,
            "count": len(chunks),
            "document_versions": versions,
            "section_types": sections,
            "chunks": chunks,
            "error": res.get("error"),
        }
    saved = write_artifact(state.run_id, args.artifact, payload)
    if saved is not None:
        payload["artifact_path"] = saved
    return emit_json(payload, exit_code=0 if passed else 1)


def cmd_provision(args: argparse.Namespace) -> int:
    state = load_state(str(args.run_id))
    tool_args: dict[str, object] = {
        "section_type": str(args.section_type),
        "number": str(args.number),
    }
    if args.document_version is not None:
        tool_args["document_version"] = str(args.document_version)

    res = run_api_helper(
        MCP_DRIVER_SNIPPET,
        {
            "mcp_url": state.mcp_url,
            "op": "call_tool",
            "tool_name": "get_provision",
            "tool_args": tool_args,
        },
    )
    expect_error = bool(args.expect_error)
    call_ok = bool(res.get("ok"))
    if expect_error:
        passed = not call_ok and bool(res.get("is_error"))
        payload: dict[str, object] = {
            "ok": passed,
            "tool": "get_provision",
            "args": tool_args,
            "expected_error": True,
            "error_type": res.get("error_type"),
            "error": res.get("error"),
        }
    else:
        doc = _dict_str_obj(res.get("structured_content"))
        content = str(doc.get("content", ""))
        passed = call_ok and bool(doc.get("eli_id"))
        payload = {
            "ok": passed,
            "tool": "get_provision",
            "args": tool_args,
            "eli_id": doc.get("eli_id"),
            "chapter_title": doc.get("chapter_title"),
            "section_number": doc.get("section_number"),
            "section_title": doc.get("section_title"),
            "citation": doc.get("citation"),
            "content_length": len(content),
            "content_preview": content[:300],
            "document": doc,
            "error": res.get("error"),
        }
    saved = write_artifact(state.run_id, args.artifact, payload)
    if saved is not None:
        payload["artifact_path"] = saved
    return emit_json(payload, exit_code=0 if passed else 1)


def cmd_classify_risk(args: argparse.Namespace) -> int:
    state = load_state(str(args.run_id))
    tool_args: dict[str, object] = {"use_case": str(args.use_case)}
    res = run_api_helper(
        MCP_DRIVER_SNIPPET,
        {
            "mcp_url": state.mcp_url,
            "op": "call_tool",
            "tool_name": "classify_ai_risk",
            "tool_args": tool_args,
        },
    )
    expect_error = bool(args.expect_error)
    expect_category = (
        str(args.expect_category) if args.expect_category is not None else None
    )
    call_ok = bool(res.get("ok"))
    if expect_error:
        passed = not call_ok and bool(res.get("is_error"))
        payload: dict[str, object] = {
            "ok": passed,
            "tool": "classify_ai_risk",
            "args": tool_args,
            "expected_error": True,
            "error_type": res.get("error_type"),
            "error": res.get("error"),
        }
    else:
        doc = _dict_str_obj(res.get("structured_content"))
        category = doc.get("category")
        confidence = doc.get("confidence")
        tier_probabilities = _dict_str_obj(doc.get("tier_probabilities"))
        citations = [_dict_str_obj(item) for item in _list_of_obj(doc.get("citations"))]
        cite_ids: list[int] = []
        for citation in citations:
            pid = citation.get("provision_id")
            if isinstance(pid, int) and not isinstance(pid, bool):
                cite_ids.append(pid)
        verified_db_citations: dict[str, object] = {}
        unresolved_cite_ids: list[int] = []
        if cite_ids:
            _, verified_db_citations = inspect_corpus(cite_ids=sorted(set(cite_ids)))
            unresolved_cite_ids = [
                cid for cid in sorted(set(cite_ids)) if str(cid) not in verified_db_citations
            ]
        confidence_valid = (
            isinstance(confidence, (int, float))
            and not isinstance(confidence, bool)
            and 0.0 <= float(confidence) <= 1.0
        )
        category_valid = isinstance(category, str) and category in VALID_RISK_CATEGORIES
        category_matches = (
            expect_category is None or category == expect_category
        )
        passed = (
            call_ok
            and category_valid
            and category_matches
            and confidence_valid
            and len(citations) > 0
            and len(cite_ids) == len(citations)
            and not unresolved_cite_ids
        )
        payload = {
            "ok": passed,
            "tool": "classify_ai_risk",
            "args": tool_args,
            "expected_category": expect_category,
            "category": category,
            "confidence": confidence,
            "tier_probabilities": tier_probabilities,
            "citation_count": len(citations),
            "citations": citations,
            "verified_db_citations": verified_db_citations,
            "unresolved_cite_ids": unresolved_cite_ids,
            "error": res.get("error"),
        }
    saved = write_artifact(state.run_id, args.artifact, payload)
    if saved is not None:
        payload["artifact_path"] = saved
    return emit_json(payload, exit_code=0 if passed else 1)


def cmd_chat(args: argparse.Namespace) -> int:
    state = load_state(str(args.run_id))
    prompt_text = str(args.prompt)
    chat_id = str(args.chat_id)
    req_body = {
        "id": chat_id,
        "trigger": "submit-message",
        "messages": [
            {
                "id": "m-1",
                "role": "user",
                "parts": [{"type": "text", "text": prompt_text}],
            }
        ],
    }
    encoded = json.dumps(req_body).encode("utf-8")
    parsed = urlparse(state.api_url)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or 8000

    conn = http.client.HTTPConnection(host, port, timeout=120.0)
    raw_lines: list[str] = []
    deltas: list[str] = []
    event_types: list[str] = []
    error_events: list[dict[str, object]] = []
    abort_events: list[dict[str, object]] = []
    rejected_attempts = 0
    malformed_sse_lines: list[str] = []
    saw_done = False
    status_code: int | None = None
    headers: dict[str, str] = {}
    transport_error: str | None = None
    try:
        conn.request(
            "POST",
            "/api/chats",
            body=encoded,
            headers={"Content-Type": "application/json"},
        )
        resp = conn.getresponse()
        status_code = resp.status
        headers = {k.lower(): v for k, v in resp.getheaders()}
        while True:
            raw_line = resp.fp.readline()
            if not raw_line:
                break
            line = raw_line.decode("utf-8", errors="replace").rstrip("\r\n")
            if not line:
                continue
            raw_lines.append(line)
            if not line.startswith("data: "):
                continue
            data_str = line.removeprefix("data: ")
            if data_str == "[DONE]":
                saw_done = True
                continue
            try:
                evt = json.loads(data_str)
            except json.JSONDecodeError:
                malformed_sse_lines.append(line)
                continue
            if isinstance(evt, dict):
                etype = str(evt.get("type", ""))
                if etype:
                    event_types.append(etype)
                if etype == "error":
                    error_events.append({str(k): v for k, v in evt.items()})
                elif etype == "abort":
                    abort_events.append({str(k): v for k, v in evt.items()})
                elif etype == "data-model-response-rejected":
                    deltas.clear()
                    rejected_attempts += 1
                elif etype == "text-delta" and isinstance(evt.get("delta"), str):
                    deltas.append(str(evt["delta"]))
    except (OSError, http.client.HTTPException) as exc:
        transport_error = f"{type(exc).__name__}: {exc}"
    finally:
        conn.close()

    answer = "".join(deltas)
    raw_cite_tags = sorted(set(CITE_RE.findall(answer)))
    numeric_ids: list[int] = []
    malformed_tags: list[str] = []
    for tag in raw_cite_tags:
        parsed_id = try_positive_int(tag)
        if parsed_id is not None:
            numeric_ids.append(parsed_id)
        else:
            malformed_tags.append(tag)

    _, resolved_cites = (
        inspect_corpus(cite_ids=numeric_ids) if numeric_ids else (None, {})
    )
    unresolved_ids = [str(pid) for pid in numeric_ids if str(pid) not in resolved_cites]

    content_type = headers.get("content-type", "")
    stream_ok = (
        transport_error is None
        and status_code == 200
        and "text/event-stream" in content_type
        and saw_done
        and bool(answer.strip())
        and not error_events
        and not abort_events
        and not malformed_sse_lines
        and not malformed_tags
        and not unresolved_ids
    )
    if bool(args.require_citations):
        passed = stream_ok and len(resolved_cites) > 0
    elif bool(args.expect_no_citations):
        passed = stream_ok and len(raw_cite_tags) == 0
    else:
        passed = stream_ok

    payload: dict[str, object] = {
        "ok": passed,
        "url": f"{state.api_url}/api/chats",
        "request": req_body,
        "status_code": status_code,
        "content_type": content_type,
        "x_vercel_ai_ui_message_stream": headers.get("x-vercel-ai-ui-message-stream"),
        "x_request_id": headers.get("x-request-id"),
        "transport_error": transport_error,
        "saw_done": saw_done,
        "event_count": len(event_types),
        "distinct_event_types": sorted(set(event_types)),
        "rejected_attempts": rejected_attempts,
        "error_events": error_events,
        "abort_events": abort_events,
        "malformed_sse_lines": malformed_sse_lines,
        "answer": answer,
        "cite_tags": raw_cite_tags,
        "malformed_cite_tags": malformed_tags,
        "unresolved_cite_ids": unresolved_ids,
        "verified_db_citations": resolved_cites,
        "sse_line_count": len(raw_lines),
    }
    if bool(args.include_raw_sse):
        payload["raw_sse_lines"] = raw_lines

    saved = write_artifact(state.run_id, args.artifact, payload)
    if saved is not None:
        payload["artifact_path"] = saved
    return emit_json(payload, exit_code=0 if passed else 1)


def cmd_db_corpus(args: argparse.Namespace) -> int:
    snapshot, _ = inspect_corpus()
    payload = dataclasses.asdict(snapshot)
    payload["ok"] = (
        snapshot.db_ok
        and snapshot.alembic_at_head
        and snapshot.chunk_count > 0
        and snapshot.embedded_chunk_count == snapshot.chunk_count
        and tuple(sorted(str(a.get("version", "")) for a in snapshot.acts))
        == EXPECTED_ACT_VERSIONS
    )
    target_run_id = str(args.run_id) if args.run_id is not None else "standalone"
    saved = write_artifact(target_run_id, args.artifact, payload)
    if saved is not None:
        payload["artifact_path"] = saved
    return emit_json(payload, exit_code=0 if bool(payload["ok"]) else 1)


def cmd_cleanup(args: argparse.Namespace) -> int:
    run_id = validate_run_id(str(args.run_id))
    spath = state_path_for(run_id)
    sdir = scratch_dir_for(run_id)
    adir = artifact_dir_for(run_id)
    if not spath.is_file():
        remove_tree(sdir)
        return emit_json(
            {
                "ok": True,
                "run_id": run_id,
                "status": "no_active_state",
                "scratch_removed": not sdir.exists(),
                "artifact_dir": str(adir),
                "artifacts_preserved": adir.is_dir(),
            }
        )

    state = load_state(run_id)
    api_outcome = terminate_owned_pid(state.api_pid, "uvicorn", state.api_port)
    mcp_outcome = terminate_owned_pid(
        state.mcp_pid, "mcp_server.server", state.mcp_port
    )
    remove_tree(Path(state.scratch_dir))
    artifacts_exist = Path(state.artifact_dir).is_dir()
    artifact_files = (
        sorted(
            str(p.relative_to(state.artifact_dir))
            for p in Path(state.artifact_dir).rglob("*")
            if p.is_file()
        )
        if artifacts_exist
        else []
    )
    return emit_json(
        {
            "ok": True,
            "run_id": run_id,
            "api": api_outcome,
            "mcp": mcp_outcome,
            "scratch_removed": not Path(state.scratch_dir).exists(),
            "artifact_dir": state.artifact_dir,
            "artifacts_preserved": artifacts_exist,
            "artifact_files": artifact_files,
        }
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="control_rag.py",
        description=(
            "Launch, doctor, drive, capture proof, and clean up isolated "
            "EU AI Act RAG (FastMCP + FastAPI) verification instances."
        ),
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_launch = sub.add_parser(
        "launch",
        help="Start isolated FastMCP + FastAPI processes on ephemeral ports.",
    )
    p_launch.add_argument("--run-id", required=True)
    p_launch.set_defaults(handler=cmd_launch)

    p_doc = sub.add_parser(
        "doctor",
        help="Read-only health check of processes, git HEAD, DB, and corpus.",
    )
    p_doc.add_argument("--run-id", required=True)
    p_doc.add_argument("--artifact", default=None)
    p_doc.set_defaults(handler=cmd_doctor)

    p_health = sub.add_parser("health", help="Drive HTTP GET /health.")
    p_health.add_argument("--run-id", required=True)
    p_health.add_argument("--expect-status", type=int, default=200)
    p_health.add_argument("--artifact", default=None)
    p_health.set_defaults(handler=cmd_health)

    p_stop_mcp = sub.add_parser(
        "stop-mcp",
        help="Stop only this run's FastMCP child PID to exercise degraded /health.",
    )
    p_stop_mcp.add_argument("--run-id", required=True)
    p_stop_mcp.set_defaults(handler=cmd_stop_mcp)

    p_start_mcp = sub.add_parser(
        "start-mcp",
        help="Restart this run's FastMCP child process on its reserved port.",
    )
    p_start_mcp.add_argument("--run-id", required=True)
    p_start_mcp.set_defaults(handler=cmd_start_mcp)

    p_restart_api = sub.add_parser(
        "restart-api",
        help="Restart this run's FastAPI child process to re-establish its lifespan MCP session.",
    )
    p_restart_api.add_argument("--run-id", required=True)
    p_restart_api.set_defaults(handler=cmd_restart_api)

    p_tools = sub.add_parser(
        "mcp-tools",
        help="List registered tools and dynamic parameter schemas from FastMCP.",
    )
    p_tools.add_argument("--run-id", required=True)
    p_tools.add_argument("--artifact", default=None)
    p_tools.set_defaults(handler=cmd_mcp_tools)

    p_search = sub.add_parser(
        "search",
        help="Drive MCP tool search_ai_act over Streamable HTTP.",
    )
    p_search.add_argument("--run-id", required=True)
    p_search.add_argument("--query", required=True)
    p_search.add_argument("--document-version", default=None)
    p_search.add_argument("--section-type", default=None)
    p_search.add_argument("--chapter-number", default=None)
    p_search.add_argument("--expect-error", action="store_true")
    p_search.add_argument("--artifact", default=None)
    p_search.set_defaults(handler=cmd_search)

    p_prov = sub.add_parser(
        "provision",
        help="Drive MCP tool get_provision over Streamable HTTP.",
    )
    p_prov.add_argument("--run-id", required=True)
    p_prov.add_argument("--section-type", required=True)
    p_prov.add_argument("--number", required=True)
    p_prov.add_argument("--document-version", default=None)
    p_prov.add_argument("--expect-error", action="store_true")
    p_prov.add_argument("--artifact", default=None)
    p_prov.set_defaults(handler=cmd_provision)

    p_prov_http = sub.add_parser(
        "provision-http",
        help="Drive HTTP GET /api/provisions/{provision_id} on FastAPI.",
    )
    p_prov_http.add_argument("--run-id", required=True)
    p_prov_http.add_argument("--provision-id", required=True)
    p_prov_http.add_argument("--expect-status", type=int, default=200)
    p_prov_http.add_argument("--artifact", default=None)
    p_prov_http.set_defaults(handler=cmd_provision_http)

    p_risk = sub.add_parser(
        "classify-risk",
        help="Drive MCP tool classify_ai_risk over Streamable HTTP.",
    )
    p_risk.add_argument("--run-id", required=True)
    p_risk.add_argument("--use-case", required=True)
    p_risk.add_argument(
        "--expect-category",
        choices=list(VALID_RISK_CATEGORIES),
        default=None,
    )
    p_risk.add_argument("--expect-error", action="store_true")
    p_risk.add_argument("--artifact", default=None)
    p_risk.set_defaults(handler=cmd_classify_risk)

    p_chat = sub.add_parser(
        "chat",
        help="Drive HTTP POST /api/chats (Vercel AI SDK v7 SSE stream).",
    )
    p_chat.add_argument("--run-id", required=True)
    p_chat.add_argument("--prompt", required=True)
    p_chat.add_argument("--chat-id", default="verify-chat-1")
    p_chat.add_argument("--require-citations", action="store_true")
    p_chat.add_argument("--expect-no-citations", action="store_true")
    p_chat.add_argument("--include-raw-sse", action="store_true")
    p_chat.add_argument("--artifact", default=None)
    p_chat.set_defaults(handler=cmd_chat)

    p_db = sub.add_parser(
        "db-corpus",
        help="Read-only inspection of ParadeDB migrations, acts, provisions, and chunks.",
    )
    p_db.add_argument("--run-id", default=None)
    p_db.add_argument("--artifact", default=None)
    p_db.set_defaults(handler=cmd_db_corpus)

    p_clean = sub.add_parser(
        "cleanup",
        help="Terminate this run's child PIDs, remove scratch state, keep proof artifacts.",
    )
    p_clean.add_argument("--run-id", required=True)
    p_clean.set_defaults(handler=cmd_cleanup)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        code = args.handler(args)
        return code if isinstance(code, int) else 1
    except HarnessError as exc:
        return emit_json({"ok": False, "error": str(exc)}, exit_code=1)


if __name__ == "__main__":
    raise SystemExit(main())
