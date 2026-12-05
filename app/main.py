from fastapi import FastAPI, File, HTTPException, UploadFile
from .csv_utils import CSVValidationError, parse_csv

app = FastAPI(title="Hospital Bulk Processing API", version="0.1.0")

async def _read_csv(file: UploadFile):
    if file.filename and not file.filename.lower().endswith(".csv"):
        raise HTTPException(400, "Upload must be a .csv file")
    try:
        return parse_csv(await file.read())
    except CSVValidationError as exc:
        raise HTTPException(422, {"message": "CSV validation failed", "errors": exc.errors})

@app.get("/health")
async def health():
    return {"status": "ok"}

@app.post("/hospitals/bulk/validate")
async def validate_csv(file: UploadFile = File(...)):
    rows = await _read_csv(file)
    return {"valid": True, "total_rows": len(rows)}