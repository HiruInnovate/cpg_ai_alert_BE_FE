import os
import uuid
import aiofiles
from fastapi import HTTPException, status, UploadFile
from backend.services.embeddings import index_text
from backend.services.logger_config import get_logger
from backend.services.normalizer import smart_normalize
from backend.services.storage import load_json, overwrite_json

# Initialize logger
logger = get_logger(__name__)

FEED_DIR = "backend/data/feeds"
os.makedirs(FEED_DIR, exist_ok=True)


async def save_upload(uploaded_file: UploadFile) -> str:
    """
    Save a FastAPI UploadFile to FEED_DIR by streaming it to disk.

    Returns the absolute path to the saved file.
    """
    

    # ensure FEED_DIR exists (assumes FEED_DIR is defined globally in the file)
    os.makedirs(FEED_DIR, exist_ok=True)

    # sanitize filename and build destination path
    original_name = getattr(uploaded_file, "filename", None) or "unnamed"
    safe_name = os.path.basename(original_name)
    fname = f"{uuid.uuid4().hex}_{safe_name}"
    path = os.path.join(FEED_DIR, fname)

    CHUNK_SIZE = 1024 * 1024  # 1 MB
    MAX_BYTES = 200 * 1024 * 1024  # optional guard - 200 MB (adjust as needed)

    total = 0
    try:
        # stream write using aiofiles to avoid blocking the event loop
        async with aiofiles.open(path, "wb") as out_f:
            while True:
                chunk = await uploaded_file.read(CHUNK_SIZE)
                if not chunk:
                    break
                await out_f.write(chunk)
                total += len(chunk)
                if total > MAX_BYTES:
                    # cleanup partial file and raise
                    await uploaded_file.close()
                    try:
                        await out_f.close()
                    except Exception:
                        pass
                    try:
                        os.remove(path)
                    except Exception:
                        pass
                    raise HTTPException(
                        status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                        detail=f"Uploaded file exceeds maximum allowed size of {MAX_BYTES} bytes."
                    )

        # ensure UploadFile internal file is closed
        try:
            await uploaded_file.close()
        except Exception:
            pass

        # log the saved file
        logger.info(f"[INGESTION] Uploaded file saved: {fname} ({total / 1024:.1f} KB)")
        return path

    except HTTPException:
        # bubble up sized-related HTTPException
        raise
    except Exception as e:
        logger.error(f"[INGESTION] Failed to save uploaded file '{original_name}': {e}", exc_info=True)
        # cleanup if partially written
        try:
            if os.path.exists(path):
                os.remove(path)
        except Exception:
            logger.debug("Failed to remove partial file after error: %s", path, exc_info=True)
        raise


def process_file(path):
    """
    Normalizes and stores uploaded data based on its detected type.
    Logs each decision branch and output count for observability.
    Supports:
      - shipment_events
      - news_articles
      - social_posts
      - logistics_performance
      - generic text docs
    """
    logger.info(f"[INGESTION] Starting processing for file: {path}")

    try:
        data = smart_normalize(path)
        print(f"[INGESTION] Normalized data from file '{path}': {type(data)}")
        dtype, items = data.get("type"), data.get("items", [])
        logger.info(f"[INGESTION] Detected file type: {dtype} | Total items: {len(items)}")

        # --- Shipment Events ---
        if dtype == "shipment_events":
            logger.info(f"[INGESTION] Processing shipment events from file '{path}'")
            existing = load_json("shipments.json")
            logger.debug(f"[INGESTION] Loaded existing shipments: {len(existing)} entries")
            existing.extend(items)
            overwrite_json("shipments.json", existing)
            logger.info(f"[INGESTION] Stored {len(items)} new shipment events (Total now: {len(existing)})")
            return {"stored": len(items), "type": dtype, "namespace": "shipments.json"}

        # --- News Articles ---
        elif dtype == "news_articles":
            logger.info(f"[INGESTION] Indexing news articles into vector DB (namespace='news_data')")
            count = index_text(items, namespace="news_data")
            logger.info(f"[INGESTION] Indexed {count} news text chunks")
            return {"indexed": count, "type": dtype, "namespace": "news_data"}

        # --- Social Posts ---
        elif dtype == "social_posts":
            logger.info(f"[INGESTION] Indexing social posts into vector DB (namespace='social_data')")
            count = index_text(items, namespace="social_data")
            logger.info(f"[INGESTION] Indexed {count} social media text chunks")
            return {"indexed": count, "type": dtype, "namespace": "social_data"}

        # --- Logistics Performance Data ---
        elif dtype == "logistics_performance":
            logger.info(f"[INGESTION] Processing logistics performance data from file '{path}'")
            existing = load_json("logistics_performance.json")
            logger.debug(f"[INGESTION] Loaded existing logistics records: {len(existing)} entries")

            # Merge and overwrite
            existing.extend(items)
            overwrite_json("logistics_performance.json", existing)
            logger.info(f"[INGESTION] Stored {len(items)} new logistics performance records (Total now: {len(existing)})")

            # Index textual version for vector search
            logger.info(f"[INGESTION] Indexing logistics performance data into vector DB (namespace='logistics_data')")
            count = index_text(items, namespace="logistics_data")
            logger.info(f"[INGESTION] Indexed {count} logistics text chunks")
            return {"stored": len(items), "indexed": count, "type": dtype, "namespace": "logistics_data"}

        # --- Generic Text Docs ---
        elif dtype == "text_doc":
            logger.info(f"[INGESTION] Indexing generic text documents (namespace='misc_data')")
            count = index_text(items, namespace="misc_data")
            logger.info(f"[INGESTION] Indexed {count} misc text chunks")
            return {"indexed": count, "type": dtype, "namespace": "misc_data"}

        # --- Unknown Type ---
        else:
            logger.warning(f"[INGESTION] Unknown file type for '{path}'. Skipping storage/indexing.")
            return {"type": "unknown", "message": "File not recognized"}

    except Exception as e:
        logger.error(f"[INGESTION] Error while processing file '{path}': {e}", exc_info=True)
        return {"error": str(e), "type": "error"}
