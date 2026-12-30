from pathlib import Path
import os

ROOT = Path(__file__).resolve().parents[2]
_DEFAULT_DATA_DIR = (
    Path("/tmp/assessment-data") if os.getenv("VERCEL") else ROOT / "data"
)
DATA_DIR = Path(os.getenv("ASSESSMENT_DATA_DIR", _DEFAULT_DATA_DIR)).resolve()
SUBMISSIONS_DIR = DATA_DIR / "submissions"
REPORTS_DIR = DATA_DIR / "reports"
TRACES_DIR = DATA_DIR / "traces"
DB_URL = os.getenv("DATABASE_URL", f"sqlite:///{(DATA_DIR / 'assessment.db').as_posix()}")
MAX_UPLOAD_BYTES = int(os.getenv("MAX_UPLOAD_BYTES", 20 * 1024 * 1024))
MAX_ARCHIVE_FILES = int(os.getenv("MAX_ARCHIVE_FILES", 2000))
MAX_UNPACKED_BYTES = int(os.getenv("MAX_UNPACKED_BYTES", 100 * 1024 * 1024))
SANDBOX_TIMEOUT = int(os.getenv("SANDBOX_TIMEOUT", 60))
SANDBOX_IMAGE = os.getenv("SANDBOX_IMAGE", "python:3.11-slim")
STEP_CAP = int(os.getenv("STEP_CAP", 30))
TOKEN_BUDGET = int(os.getenv("TOKEN_BUDGET", 12000))
DISAGREEMENT_THRESHOLD = float(os.getenv("DISAGREEMENT_THRESHOLD", 0.20))

for directory in (DATA_DIR, SUBMISSIONS_DIR, REPORTS_DIR, TRACES_DIR):
    directory.mkdir(parents=True, exist_ok=True)
