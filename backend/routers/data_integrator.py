# backend/api/data_integrator.py
from fastapi import APIRouter, UploadFile, File, HTTPException

from backend.services.ingestion import save_upload, process_file
from backend.services.logger_config import get_logger

router = APIRouter()
logger = get_logger(__name__)


@router.post("/upload")
async def upload_data(file: UploadFile = File(...)):
    """
    Uploads and processes a file for RCA enrichment.
    Supported types: CSV, JSON, TXT.
    """
    try:
        # ✅ Step 1. Save uploaded file locally
        path = save_upload(file)

        # ✅ Step 2. Process the file (auto detect data type & normalize)
        result = process_file(path)

        # ✅ Step 3. Return success response
        return {
            "status": "success",
            "message": "File successfully processed.",
            "filename": file.filename,
            "result": result
        }

    except Exception as e:
        logger.error(f"Data Integration failed: {e}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"Error processing file: {str(e)}"
        )
