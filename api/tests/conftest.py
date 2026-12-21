import os
from pathlib import Path

if not (Path(".env").exists() or Path("../.env").exists()):
    os.environ.setdefault("ENV_ID", "testing")
