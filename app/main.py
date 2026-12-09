from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from app.routers.telemetry import router as telemetry_router
from app.routers.devices import router as devices_router
from app.routers.zones import router as zones_router
from app.routers.farms import router as farms_router

app = FastAPI(title="Field Telemetry API")
app.include_router(telemetry_router)
app.include_router(devices_router)
app.include_router(zones_router)
app.include_router(farms_router)


@app.exception_handler(HTTPException)
async def request_error_handler(request, exc: HTTPException):
    # Use 422 for both invalid encoding and malformed JSON.
    if exc.status_code == 400 and exc.detail == "There was an error parsing the body":
        return JSONResponse(status_code=422, content={"detail": "Request body must contain valid JSON"})
    return await http_exception_handler(request, exc)


@app.exception_handler(RequestValidationError)
async def validation_error_handler(request, exc: RequestValidationError):
    # Raw input may contain NaN or sensitive data; leave it out of errors.
    return JSONResponse(status_code=422, content={"detail": [
        {"loc": error["loc"], "msg": error["msg"], "type": error["type"]}
        for error in exc.errors()
    ]})


@app.get("/health")
def health_check():
    return {"status": "ok"}
