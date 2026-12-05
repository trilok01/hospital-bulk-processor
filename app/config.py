import os

HOSPITAL_API_BASE_URL = os.getenv("HOSPITAL_API_BASE_URL", "https://hospital-directory.onrender.com")
MAX_CSV_ROWS = int(os.getenv("MAX_CSV_ROWS", "20"))
MAX_FILE_BYTES = int(os.getenv("MAX_FILE_BYTES", str(256 * 1024)))
CONCURRENCY = int(os.getenv("CONCURRENCY", "5"))      # parallel calls to the upstream API
REQUEST_TIMEOUT = float(os.getenv("REQUEST_TIMEOUT", "30"))
MAX_RETRIES = int(os.getenv("MAX_RETRIES", "3"))
RETRY_BACKOFF = float(os.getenv("RETRY_BACKOFF", "0.5"))
