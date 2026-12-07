from fastapi import FastAPI

app = FastAPI(title="Field Telemetry API")


@app.get("/health")
def health_check():
    return {"status": "ok"}